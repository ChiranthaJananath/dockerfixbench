"""
Ablation switch tests.

`--dry-run` synthesises records without ever entering the pipeline, so it
can validate the harness plumbing but says nothing about whether the
ablation flags change what the pipeline *does*. That gap is how C0, C1
and C2 came to run identical code while reporting as separate conditions.

These tests close it by driving the real LangGraph pipeline with four
seams replaced by counting doubles — the triage LLM, the specialist LLM,
the relevance judge LLM, the retriever and the web search — and asserting
the call counts each configuration is defined by.

A counter that never fires proves nothing, so `test_c5_*` is included as
a positive control: it exercises the same seams and asserts they DO get
called. If the doubles were installed in the wrong place, C3 fails and
the zero-count assertions elsewhere are revealed as vacuous.
"""
from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.schemas.episode import ContainerMetrics, ContainerState, LogEpisode


# Mocked LLM replies. The specialist's command is a sentinel that the
# deterministic ladder could never produce, so "did the LLM decide this?"
# is answerable from the proposal alone.
LLM_COMMAND = "LLM_PROPOSED_COMMAND"

TRIAGE_REPLY = (
    '{"is_error": true, "category": "network", "severity": "high", '
    '"confidence": 0.9, "summary": "connection refused"}'
)
SPECIALIST_REPLY = (
    '{"command": "' + LLM_COMMAND + '", "confidence": 0.9, '
    '"reason": "mocked specialist"}'
)
JUDGE_REPLY = (
    '{"per_doc": ["relevant"], "aggregate_quality": 0.95, "refined_query": ""}'
)


class CallLog:
    """Records which seams the pipeline touched, and how often."""

    def __init__(self) -> None:
        self.llm: list[str] = []       # labels: triage | specialist | judge
        self.retrieve: list[tuple] = []
        self.web: list[str] = []
        self.scorer: list[int] = []

    def __repr__(self) -> str:  # surfaces in assertion failures
        return (f"CallLog(llm={self.llm}, retrieve={len(self.retrieve)}, "
                f"web={len(self.web)}, scorer={len(self.scorer)})")


class FakeLLM:
    """Stand-in for a chat model: counts the call, returns canned JSON."""

    def __init__(self, log: CallLog, label: str, reply: str) -> None:
        self._log = log
        self._label = label
        self._reply = reply

    def invoke(self, prompt, *args, **kwargs):
        self._log.llm.append(self._label)
        return SimpleNamespace(content=self._reply)


@pytest.fixture
def episode() -> LogEpisode:
    """
    A network fault both the LLM and the keyword fallback classify the
    same way, so a difference between configurations cannot be explained
    by them disagreeing about the category.
    """
    now = datetime.now(timezone.utc)
    return LogEpisode(
        container_name="test-api",
        window_start=now,
        window_end=now,
        lines=[
            "INFO  starting api server",
            "ERROR dial tcp 10.0.0.5:5432: connection refused",
        ],
        metrics=ContainerMetrics(),
        state=ContainerState(status="running", exit_code=None, restart_count=0),
    )


@pytest.fixture
def seams(monkeypatch) -> CallLog:
    """
    Replace every outbound dependency with a counting double.

    Each is patched where the *caller* looked the name up, not where it
    was defined, because `from x import y` binds a new reference.
    """
    log = CallLog()

    import app.services.rag.adaptive_rag as rag_mod
    import app.services.rag.relevance_scorer as scorer_mod
    import app.services.specialists.base as base_mod
    import app.services.triage.triage_agent as triage_mod
    from app.services.rag.retriever import RetrievedDoc

    monkeypatch.setattr(triage_mod, "get_triage_llm",
                        lambda: FakeLLM(log, "triage", TRIAGE_REPLY))
    monkeypatch.setattr(base_mod, "get_main_llm",
                        lambda: FakeLLM(log, "specialist", SPECIALIST_REPLY))
    monkeypatch.setattr(scorer_mod, "get_judge_llm",
                        lambda: FakeLLM(log, "judge", JUDGE_REPLY))

    def fake_retrieve(query, namespace=None, k=None):
        log.retrieve.append((query, namespace))
        return [RetrievedDoc(
            id=1,
            content="Seed doc: restart the container to clear a stale socket.",
            meta="seed|network|1",
            namespace=namespace or "general",
            distance=0.1,
        )]

    def fake_web(query):
        log.web.append(query)
        return "web snippet about connection refused"

    # Counts the judge invocation but runs the real scorer, so the
    # scorer's own USE_LLM guard is still under test.
    real_score = scorer_mod.score

    def counting_score(ep, docs):
        log.scorer.append(len(docs))
        return real_score(ep, docs)

    monkeypatch.setattr(rag_mod, "retrieve", fake_retrieve)
    monkeypatch.setattr(rag_mod, "web_search", fake_web)
    monkeypatch.setattr(rag_mod, "score_relevance", counting_score)

    return log


def run_pipeline(episode: LogEpisode):
    """Drive the deployed graph, exactly as the harness does."""
    from app.services.orchestrator.graph import build_graph

    return build_graph().invoke({"episode": episode})


def apply(config_name: str) -> None:
    from eval.harness.run_eval import apply_config

    apply_config(config_name)


# ----------------------------------------------------------------------
# C0 — deterministic baseline: no LLM, no retrieval
# ----------------------------------------------------------------------


def test_c0_makes_no_llm_and_no_retrieval_calls(seams, episode):
    apply("C0_deterministic")
    result = run_pipeline(episode)

    assert seams.llm == [], f"C0 must call no LLM at all, got {seams.llm}"
    assert seams.retrieve == [], "C0 must not retrieve"
    assert seams.web == [], "C0 must not reach the web"
    assert seams.scorer == [], "C0 must not score relevance"

    proposal = result["proposal"]
    assert proposal.source == "fallback"
    assert proposal.command != LLM_COMMAND
    assert "restart()" in proposal.command, proposal.command


def test_c0_triage_uses_the_keyword_fallback(seams, episode):
    apply("C0_deterministic")
    result = run_pipeline(episode)

    triage = result["triage"]
    assert seams.llm == []
    assert triage.is_error is True
    assert triage.category == "network"
    assert "USE_LLM=False" in triage.summary


def test_c0_relevance_scorer_never_calls_the_judge(seams, episode):
    """
    The scorer is unreachable from C0's specialist path, so its own guard
    is asserted directly — it must hold for any future caller too.
    """
    from app.core.config import settings
    from app.services.rag.relevance_scorer import score
    from app.services.rag.retriever import RetrievedDoc

    apply("C0_deterministic")
    assert settings.USE_LLM is False

    docs = [RetrievedDoc(id=1, content="doc", meta=None,
                         namespace="network", distance=0.25)]
    verdict = score(episode, docs)

    assert seams.llm == [], "the relevance judge must not be invoked"
    assert verdict.refined_query == "", "no LLM-authored query rewrite"
    assert verdict.quality == pytest.approx(0.75)


# ----------------------------------------------------------------------
# C1 — LLM, but no retrieval
# ----------------------------------------------------------------------


def test_c1_calls_the_llm_but_never_retrieves(seams, episode):
    apply("C1_no_rag")
    result = run_pipeline(episode)

    assert "triage" in seams.llm, f"C1 must use the triage LLM, got {seams.llm}"
    assert "specialist" in seams.llm, f"C1 must use the specialist LLM, got {seams.llm}"
    assert seams.retrieve == [], "C1 must not retrieve"
    assert seams.web == [], "C1 must not reach the web"
    assert seams.scorer == [], "C1 must not score relevance"
    assert result["proposal"] is not None


def test_c1_specialist_does_not_take_the_deterministic_shortcut(seams, episode):
    """
    The distinction between C1 and C0. With retrieval disabled the RAG
    outcome carries source "none" and no deterministic command, so the
    specialist must reason with the LLM on the episode alone rather than
    falling through to the ladder.
    """
    apply("C1_no_rag")
    result = run_pipeline(episode)

    proposal = result["proposal"]
    assert proposal.source == "none", (
        "source 'fallback' here would mean the specialist short-circuited "
        "to the deterministic ladder, making C1 a duplicate of C0"
    )
    assert proposal.command == LLM_COMMAND, (
        f"the command must come from the LLM, got {proposal.command!r}"
    )
    assert "client.containers.get" not in proposal.command


def test_c1_retrieval_disabled_outcome_is_source_none(seams, episode):
    """
    Asserts the short-circuit directly. `seams` is required even though
    nothing should call them: without it, a regression here would reach
    the real embedder and database instead of failing cleanly.
    """
    from app.core.config import settings
    from app.services.rag.adaptive_rag import adaptive_retrieve

    apply("C1_no_rag")
    assert settings.ABLATION_DISABLE_RETRIEVAL is True

    outcome = adaptive_retrieve(episode, namespace="network")
    assert outcome.source == "none"
    assert outcome.context == "(retrieval disabled)"
    assert outcome.iterations == 0
    assert outcome.deterministic_command is None
    assert seams.retrieve == []
    assert seams.web == []


# ----------------------------------------------------------------------
# C2 — one-shot retrieval, no relevance scoring
# ----------------------------------------------------------------------


def test_c3_retrieves_exactly_once_without_scoring(seams, episode):
    apply("C2_oneshot_rag")
    result = run_pipeline(episode)

    assert len(seams.retrieve) == 1, (
        f"C3 is one-shot retrieval; got {len(seams.retrieve)} calls"
    )
    assert seams.scorer == [], "C3 must not score relevance"
    assert "judge" not in seams.llm, f"C3 must not invoke the judge, got {seams.llm}"
    assert "specialist" in seams.llm
    assert seams.web == [], "C3 must not reach the web when retrieval succeeds"

    proposal = result["proposal"]
    assert proposal.source == "rag"
    assert proposal.command == LLM_COMMAND


# ----------------------------------------------------------------------
# C5 — positive control: the same seams must fire here
# ----------------------------------------------------------------------


def test_c5_exercises_retrieval_and_the_relevance_judge(seams, episode):
    """
    Guards against vacuous zero-count assertions above. If the doubles
    were patched in the wrong module the counters would read zero
    everywhere and every ablation test would pass for the wrong reason.
    """
    apply("C3_adaptive_rag")
    result = run_pipeline(episode)

    assert len(seams.retrieve) >= 1, "C5 must retrieve"
    assert len(seams.scorer) >= 1, "C5 must score relevance"
    assert "judge" in seams.llm, f"C5 must invoke the judge, got {seams.llm}"
    assert result["proposal"].source == "rag"


def test_ablation_arms_differ_in_rag_source(seams, episode):
    """The property the harness warns about, asserted directly."""
    sources = {}
    for config in ("C0_deterministic", "C1_no_rag", "C2_oneshot_rag"):
        seams.llm.clear()
        seams.retrieve.clear()
        seams.scorer.clear()
        apply(config)
        sources[config] = run_pipeline(episode)["proposal"].source

    assert sources == {
        "C0_deterministic": "fallback",
        "C1_no_rag": "none",
        "C2_oneshot_rag": "rag",
    }, sources
    assert len(set(sources.values())) == 3, "the three arms must be distinguishable"


# ----------------------------------------------------------------------
# apply_config() hygiene
# ----------------------------------------------------------------------


def test_apply_config_raises_on_unknown_key(monkeypatch):
    """
    An unknown key used to be parked in os.environ, where nothing read
    it — the silent failure that made the flags inert.
    """
    import os

    from eval.harness.run_eval import CONFIGS, apply_config

    monkeypatch.setitem(CONFIGS, "CX_typo", {"ABLATION_DISABLE_RETRIEVEL": True})

    with pytest.raises(KeyError, match="ABLATION_DISABLE_RETRIEVEL"):
        apply_config("CX_typo")

    assert "ABLATION_DISABLE_RETRIEVEL" not in os.environ, (
        "the key must not be written to the environment"
    )


def test_every_config_key_exists_on_settings():
    """Catches a flag renamed in Settings but left behind in the matrix."""
    from app.core.config import Settings
    from eval.harness.run_eval import CONFIGS

    unknown = {
        (name, key)
        for name, cfg in CONFIGS.items()
        for key in cfg
        if key not in Settings.model_fields
    }
    assert not unknown, f"CONFIGS references settings that do not exist: {unknown}"


def test_c7_then_c1_does_not_leak_auto_execute():
    """
    Configurations are applied to a long-lived settings singleton, so
    each one has to start from the declared defaults. Otherwise C5's
    AUTO_EXECUTE_FIXES=True would silently make every later arm execute.
    """
    from app.core.config import settings

    apply("C5_full")
    assert settings.AUTO_EXECUTE_FIXES is True
    assert settings.ENABLE_VERIFIER_WRITEBACK is True

    apply("C1_no_rag")
    assert settings.AUTO_EXECUTE_FIXES is False, (
        "AUTO_EXECUTE_FIXES leaked from C5 into C1"
    )
    assert settings.ENABLE_VERIFIER_WRITEBACK is True  # declared default
    assert settings.USE_LLM is True
    assert settings.ABLATION_DISABLE_RETRIEVAL is True


def test_current_config_flags_reports_the_six_managed_settings():
    """
    A record's config_flags must show what the pipeline really ran under,
    so an ablation arm cannot be mislabelled after the fact.
    """
    from eval.harness.run_eval import MANAGED_SETTINGS, current_config_flags

    apply("C0_deterministic")
    flags = current_config_flags()
    assert set(flags) == set(MANAGED_SETTINGS)
    assert len(flags) == 6, flags
    assert flags["USE_LLM"] is False
    assert flags["AUTO_EXECUTE_FIXES"] is False

    apply("C5_full")
    flags = current_config_flags()
    assert flags["USE_LLM"] is True
    assert flags["AUTO_EXECUTE_FIXES"] is True
    assert flags["ENABLE_VERIFIER_WRITEBACK"] is True


def test_config_flags_are_json_serialisable():
    """asdict() output is written straight to JSONL."""
    import json

    from eval.harness.run_eval import current_config_flags

    apply("C3_adaptive_rag")
    assert json.loads(json.dumps(current_config_flags()))["USE_LLM"] is True


def test_verifier_wait_defaults_to_the_deployed_setting():
    """
    The harness must observe a container for as long as the live verifier
    would, or its verdicts are not comparable with production behaviour.
    """
    import argparse
    import inspect

    from app.core.config import settings
    from eval.harness.run_eval import main, run_scenario

    # the CLI default defers rather than hard-coding a number
    source = inspect.getsource(main)
    assert '--verifier-wait", type=int, default=None' in source, source[:200]
    assert "default=15" not in source

    # and run_scenario resolves None from the setting
    assert run_scenario.__defaults__[-1] is None
    assert isinstance(settings.VERIFIER_WAIT_SECONDS, int)
    assert argparse  # imported for clarity about what is being asserted


def test_decision_record_carries_the_verification_window():
    from eval.harness.run_eval import DecisionRecord

    assert "verifier_window_s" in DecisionRecord.__dataclass_fields__
    rec = DecisionRecord(
        scenario_id="s", fault_class="network", frequency_tier="high",
        remediable=True, config="C5_full", run_index=0, container_name="c",
        verifier_window_s=30,
    )
    assert rec.verifier_window_s == 30


def test_apply_config_resets_flags_a_config_does_not_mention():
    """C1 never mentions USE_LLM=False, so C0's value must not survive."""
    from app.core.config import settings

    apply("C0_deterministic")
    assert settings.USE_LLM is False

    apply("C2_oneshot_rag")
    assert settings.USE_LLM is True
    assert settings.ABLATION_DISABLE_RETRIEVAL is False


# ----------------------------------------------------------------------
# The harness warning that catches a regression in CI-free runs
# ----------------------------------------------------------------------


def _record(config: str, scenario_id: str, rag_source: str):
    from eval.harness.run_eval import DecisionRecord

    return DecisionRecord(
        scenario_id=scenario_id, fault_class="network", frequency_tier="high",
        remediable=True, config=config, run_index=0,
        container_name="c", rag_source=rag_source,
    )


def test_check_ablation_distinct_warns_on_identical_distributions(capsys):
    """
    The regression signal for a real run: if the flags stop being read,
    the arms collapse onto the same rag_source distribution.
    """
    from eval.harness.run_eval import check_ablation_distinct

    records = [
        _record(cfg, sid, "fallback")
        for cfg in ("C0_deterministic", "C1_no_rag", "C2_oneshot_rag")
        for sid in ("s1", "s2")
    ]
    assert check_ablation_distinct(records) is False

    err = capsys.readouterr().err
    assert "indistinguishable" in err
    assert "C0_deterministic" in err and "C2_oneshot_rag" in err


def test_check_ablation_distinct_accepts_differing_distributions(capsys):
    from eval.harness.run_eval import check_ablation_distinct

    records = [
        _record("C0_deterministic", "s1", "fallback"),
        _record("C1_no_rag", "s1", "none"),
        _record("C2_oneshot_rag", "s1", "rag"),
    ]
    assert check_ablation_distinct(records) is True
    assert "indistinguishable" not in capsys.readouterr().err


def test_check_ablation_distinct_compares_only_shared_scenarios(capsys):
    """
    An interrupted run leaves one arm with fewer scenarios. Comparing
    whole runs would then raise a false alarm, so only the scenarios the
    arms share are compared.
    """
    from eval.harness.run_eval import check_ablation_distinct

    records = [
        _record("C0_deterministic", "s1", "fallback"),
        _record("C0_deterministic", "s2", "fallback"),
        _record("C1_no_rag", "s1", "none"),
    ]
    assert check_ablation_distinct(records) is True
    assert "indistinguishable" not in capsys.readouterr().err


def test_rag_source_distribution_counts_per_config():
    from eval.harness.run_eval import rag_source_distribution

    records = [
        _record("C2_oneshot_rag", "s1", "rag"),
        _record("C2_oneshot_rag", "s2", "rag"),
        _record("C2_oneshot_rag", "s3", "fallback"),
        _record("C0_deterministic", "s1", "fallback"),
    ]
    assert rag_source_distribution(records, "C2_oneshot_rag") == {
        "fallback": 1, "rag": 2,
    }
    assert rag_source_distribution(records, "C0_deterministic") == {"fallback": 1}


# ----------------------------------------------------------------------
# Calibrator and verifier write-back
# ----------------------------------------------------------------------


def test_calibrator_treats_source_none_like_fallback():
    """
    A proposal made with no evidence must not outscore one made from a
    retrieved document. "none" has no band of its own and falls through
    to the weakest one.
    """
    from app.services.decision.confidence_calibrator import calibrate

    assert calibrate(0.95, "none", 0.9) == calibrate(0.95, "fallback", 0.9)
    assert calibrate(0.95, "none", 0.9) < calibrate(0.95, "rag", 0.9)


@pytest.mark.parametrize("enabled", [True, False])
def test_verifier_writeback_respects_the_flag(monkeypatch, enabled):
    """
    The FixOutcome row is written either way; only the RAG write is gated.

    VERIFIER_MIN_SUCCESSES is pinned to 1 so this isolates the
    ENABLE_VERIFIER_WRITEBACK flag from the N-success threshold, which
    tests/test_verification.py covers separately.
    """
    import app.services.verification.checks as checks
    import app.services.verification.verifier_agent as verifier

    from app.core.config import settings

    settings.ENABLE_VERIFIER_WRITEBACK = enabled
    settings.VERIFIER_MIN_SUCCESSES = 1
    settings.VERIFIER_WAIT_SECONDS = 0

    writes: list[tuple] = []
    outcomes: list[object] = []

    class FakeSession:
        def add(self, obj):
            outcomes.append(obj)

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

        def query(self, *a, **kw):
            return self

        def filter(self, *a, **kw):
            return self

        def order_by(self, *a, **kw):
            return self

        def all(self):
            # (raw_signature, raw_command, success) for the row just added
            # -- a run of one, which VERIFIER_MIN_SUCCESSES=1 is enough for
            return [("exit=1|connection refused", "restart", True)]

    monkeypatch.setattr(verifier, "SessionLocal", lambda: FakeSession())
    monkeypatch.setattr(checks, "verify_fix", lambda *a, **kw: (True, "held"))
    monkeypatch.setattr(verifier, "_write_back_to_rag",
                        lambda *a: writes.append(a))

    verifier._verify_and_writeback(
        container_name="test-api",
        category="network",
        error_signature="exit=1|connection refused",
        normalized_signature="exit=#|connection refused",
        executed_command="restart",
        confidence=0.9,
    )

    assert len(outcomes) == 1, "the FixOutcome row must be written regardless"
    assert len(writes) == (1 if enabled else 0)


# ----------------------------------------------------------------------
# The ladder is contiguous, and renumbering changed only the names
#
# It used to read C0, C1, C3, C5, C6, C7 -- gaps left by configurations
# dropped during design, which invite a reader to wonder what C2 and C4 were
# and whether they are missing from the results.
# ----------------------------------------------------------------------

#: The settings each configuration had BEFORE the renumbering, keyed by the
#: new name. Frozen here rather than read from CONFIGS, so a change to the
#: settings cannot pass by changing both sides at once.
CONFIGS_BEFORE_RENUMBERING = {
    "C0_deterministic": {
        "USE_LLM": False,
        "ABLATION_DISABLE_ADAPTIVE_RAG": True,
        "ABLATION_DISABLE_CALIBRATION": True,
    },
    "C1_no_rag": {
        "USE_LLM": True,
        "ABLATION_DISABLE_RETRIEVAL": True,
        "ABLATION_DISABLE_ADAPTIVE_RAG": True,
        "ABLATION_DISABLE_CALIBRATION": True,
    },
    # was C3_oneshot_rag
    "C2_oneshot_rag": {
        "USE_LLM": True,
        "ABLATION_DISABLE_ADAPTIVE_RAG": True,
        "ABLATION_DISABLE_CALIBRATION": True,
    },
    # was C5_adaptive_rag
    "C3_adaptive_rag": {
        "USE_LLM": True,
        "ABLATION_DISABLE_ADAPTIVE_RAG": False,
        "ABLATION_DISABLE_CALIBRATION": True,
    },
    # was C6_calibrated
    "C4_calibrated": {
        "USE_LLM": True,
        "ABLATION_DISABLE_ADAPTIVE_RAG": False,
        "ABLATION_DISABLE_CALIBRATION": False,
    },
    # was C7_full
    "C5_full": {
        "USE_LLM": True,
        "ABLATION_DISABLE_ADAPTIVE_RAG": False,
        "ABLATION_DISABLE_CALIBRATION": False,
        "AUTO_EXECUTE_FIXES": True,
        "ENABLE_VERIFIER_WRITEBACK": True,
    },
}


def test_the_ladder_is_c0_to_c5_with_no_gaps():
    from eval.harness.run_eval import CONFIGS

    names = list(CONFIGS)

    assert [n.split("_")[0] for n in names] == ["C0", "C1", "C2", "C3", "C4", "C5"]
    assert names == ["C0_deterministic", "C1_no_rag", "C2_oneshot_rag",
                     "C3_adaptive_rag", "C4_calibrated", "C5_full"]


def test_renumbering_changed_names_and_nothing_else():
    """
    The whole point of the rename: the ladder reads straight, and every
    configuration still sets exactly what it set before.
    """
    from eval.harness.run_eval import CONFIGS

    assert set(CONFIGS) == set(CONFIGS_BEFORE_RENUMBERING)
    for name, expected in CONFIGS_BEFORE_RENUMBERING.items():
        assert CONFIGS[name] == expected, name


def test_the_ladder_adds_exactly_one_component_per_step():
    """
    Each step turns on one thing. If two changed at once, the difference
    between adjacent configurations would not attribute to anything.
    """
    from eval.harness.run_eval import CONFIGS, MANAGED_SETTINGS

    def effective(name):
        from app.core.config import Settings

        defaults = {k: getattr(Settings(), k) for k in MANAGED_SETTINGS}
        return {**defaults, **CONFIGS[name]}

    steps = [
        ("C0_deterministic", "C1_no_rag", {"USE_LLM", "ABLATION_DISABLE_RETRIEVAL"}),
        ("C1_no_rag", "C2_oneshot_rag", {"ABLATION_DISABLE_RETRIEVAL"}),
        ("C2_oneshot_rag", "C3_adaptive_rag", {"ABLATION_DISABLE_ADAPTIVE_RAG"}),
        ("C3_adaptive_rag", "C4_calibrated", {"ABLATION_DISABLE_CALIBRATION"}),
        # C5 also states ENABLE_VERIFIER_WRITEBACK=True, but that is already
        # the default, so it is not a CHANGE. It matters only under
        # --writeback: the ordinary scenario path calls the verifier without
        # the write-back, so no configuration can contaminate the corpus for
        # the next one.
        ("C4_calibrated", "C5_full", {"AUTO_EXECUTE_FIXES"}),
    ]
    for lower, upper, expected in steps:
        a, b = effective(lower), effective(upper)
        changed = {k for k in a if a[k] != b[k]}
        assert changed == expected, (lower, upper, changed)


def test_the_write_back_and_injection_suites_point_at_the_full_config():
    from eval.harness.injection import INJECTION_CONFIG
    from eval.harness.run_eval import CONFIGS, ROUNDS_CONFIG

    assert ROUNDS_CONFIG == "C5_full"
    assert INJECTION_CONFIG == "C5_full"
    assert ROUNDS_CONFIG in CONFIGS and INJECTION_CONFIG in CONFIGS


def test_no_old_config_name_survives_in_code_or_docs():
    """
    A stale name in a command line or a document sends someone to a
    configuration that no longer exists. Results files are exempt: they
    record what a previous run produced, under the names it used.
    """
    from pathlib import Path

    old_names = ("C3_oneshot_rag", "C5_adaptive_rag", "C6_calibrated",
                 "C7_full")
    roots = [Path("app"), Path("eval/harness"), Path("eval/scenarios"),
             Path("tests"), Path("scripts")]
    files = [p for root in roots for p in root.rglob("*.py")]
    files += [Path("eval/README.md"), Path("EVALUATION_METHODOLOGY.md")]

    for path in files:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        for name in old_names:
            if path.name == "test_ablation.py" and "was " + name in text:
                continue  # the mapping comments in this file
            assert name not in text, f"{path}: {name}"
