"""
An unusable LLM reply must never pass as an answer.

All three call sites parsed their reply with a `_safe_json` that returns `{}`
for anything it cannot read, and `{}` plus a default is a plausible answer:

  * the judge got `aggregate_quality` 0.0 -- "nothing retrieved is relevant",
    which is a real verdict. It sends the adaptive loop to the web and then to
    the deterministic ladder, so the one configuration whose whole point is
    the judge scores worse for a parse failure that nothing reported;
  * triage got `is_error=False`;
  * the specialist got no command and fell through to the ladder.

The trigger was a token budget: the judge was built with `max_tokens=256`
while a reasoning model spends tokens thinking before it emits anything. Run
out mid-thought and the content is empty. The budget is fixed, and the
failure is now counted -- because the next model will have a different
appetite.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.llm import failures


@pytest.fixture(autouse=True)
def clean_counts():
    failures.reset()
    yield
    failures.reset()


def reply(content):
    return SimpleNamespace(content=content)


def episode_for(line: str = "ERROR write failed: no space left on device"):
    from datetime import datetime, timezone

    from app.schemas.episode import (ContainerMetrics, ContainerState,
                                     LogEpisode)

    now = datetime.now(timezone.utc)
    return LogEpisode(
        container_name="dfb-test-1", window_start=now, window_end=now,
        lines=["INFO booting", line], metrics=ContainerMetrics(),
        state=ContainerState(status="running", exit_code=1),
    )


def docs(distance: float = 0.2):
    from app.services.rag.retriever import RetrievedDoc

    return [RetrievedDoc(id=1, content="disk guidance", meta="m",
                         namespace="disk", distance=distance,
                         source="eval-seed-v1", raw_distance=distance)]


# ----------------------------------------------------------------------
# The token budget
# ----------------------------------------------------------------------


def test_the_judge_gets_the_same_token_budget_as_everything_else():
    """
    256 was the whole budget a reasoning model had to think AND answer in.
    """
    from app.core.config import settings
    from app.llm.factory import chat_kwargs

    assert chat_kwargs(0.0)["max_tokens"] == settings.MAX_TOKENS
    assert settings.MAX_TOKENS > 256


def test_no_client_hardcodes_its_own_budget():
    import inspect

    import app.llm.factory as factory

    source = inspect.getsource(factory)
    body = source[source.index("def chat_kwargs"):]

    assert "max_tokens=256" not in source
    # every builder goes through the shared kwargs
    assert body.count("chat_kwargs(") >= 3


def test_the_budget_is_provider_independent():
    """
    temperature and max_tokens are the two arguments ChatGroq and ChatOllama
    share, so re-enabling the local triage model picks up the same budget.
    """
    from app.llm.factory import chat_kwargs

    assert set(chat_kwargs(0.0)) == {"model", "temperature", "max_tokens"}
    assert chat_kwargs(0.3)["temperature"] == 0.3


# ----------------------------------------------------------------------
# What counts as unusable
# ----------------------------------------------------------------------


@pytest.mark.parametrize("raw,data,expected", [
    ("", {}, "empty reply"),
    ("   \n ", {}, "empty reply"),
    ("I think the docs are fine", {}, "unparseable JSON"),
    ('{"per_doc": []}', {"per_doc": []}, "no 'aggregate_quality' field"),
    ('{"aggregate_quality": 0.0}', {"aggregate_quality": 0.0}, None),
])
def test_the_three_failure_kinds_are_told_apart(raw, data, expected):
    """
    Distinct because the causes differ: empty means the budget ran out,
    unparseable means the format was ignored, missing field means a different
    question was answered. Collapsing them into a default hid all three.
    """
    assert failures.unusable_reason(raw, data, "aggregate_quality") == expected


def test_a_judged_zero_is_not_a_failure():
    """
    The distinction that matters: 0.0 from a judge that read the documents is
    a verdict and must be kept.
    """
    assert failures.unusable_reason('{"aggregate_quality": 0.0}',
                                    {"aggregate_quality": 0.0},
                                    "aggregate_quality") is None


# ----------------------------------------------------------------------
# The judge
# ----------------------------------------------------------------------


@pytest.fixture
def judge(monkeypatch):
    def install(content):
        import app.services.rag.relevance_scorer as scorer

        monkeypatch.setattr(scorer, "get_judge_llm",
                            lambda: SimpleNamespace(invoke=lambda p: reply(content)))
        return scorer

    return install


def test_an_empty_judge_reply_falls_back_and_is_counted(judge):
    scorer = judge("")

    verdict = scorer.score(episode_for(), docs(distance=0.2))

    assert failures.snapshot().judge == 1
    # the distance fallback, not a verdict of zero
    assert verdict.quality == pytest.approx(0.8)
    assert verdict.per_doc == ["unknown"]
    assert verdict.refined_query == ""


def test_a_reply_with_no_aggregate_quality_falls_back_and_is_counted(judge):
    scorer = judge('{"per_doc": ["relevant"], "refined_query": "try again"}')

    verdict = scorer.score(episode_for(), docs(distance=0.3))

    assert failures.snapshot().judge == 1
    assert verdict.quality == pytest.approx(0.7)


def test_unparseable_prose_falls_back_and_is_counted(judge):
    scorer = judge("The documents look broadly relevant to me.")

    scorer.score(episode_for(), docs())

    assert failures.snapshot().judge == 1


def test_a_valid_reply_is_used_and_counts_no_failure(judge):
    scorer = judge('{"per_doc": ["relevant"], "aggregate_quality": 0.93, '
                   '"refined_query": ""}')

    verdict = scorer.score(episode_for(), docs(distance=0.9))

    assert failures.snapshot().judge == 0
    assert verdict.quality == pytest.approx(0.93), "the judge's number, not the distance"
    assert verdict.per_doc == ["relevant"]


def test_a_genuine_zero_from_the_judge_is_kept(judge):
    """
    The case the fallback must not steal: the judge read the documents and
    found them irrelevant. Its 0.0 has to survive, or the adaptive loop never
    reaches the web.
    """
    scorer = judge('{"per_doc": ["irrelevant"], "aggregate_quality": 0.0, '
                   '"refined_query": "disk full root cause"}')

    verdict = scorer.score(episode_for(), docs(distance=0.1))

    assert failures.snapshot().judge == 0
    assert verdict.quality == 0.0, "not the 0.9 the distance heuristic would give"
    assert verdict.refined_query == "disk full root cause"


def test_an_exception_from_the_judge_is_counted_too(monkeypatch):
    import app.services.rag.relevance_scorer as scorer

    def boom():
        raise RuntimeError("rate limited")

    monkeypatch.setattr(scorer, "get_judge_llm",
                        lambda: SimpleNamespace(invoke=lambda p: boom()))

    verdict = scorer.score(episode_for(), docs(distance=0.4))

    assert failures.snapshot().judge == 1
    assert verdict.quality == pytest.approx(0.6)


def test_no_documents_is_not_a_failure(judge):
    scorer = judge("")

    verdict = scorer.score(episode_for(), [])

    assert verdict.quality == 0.0
    assert failures.snapshot().judge == 0, "the judge was never called"


# ----------------------------------------------------------------------
# Triage
# ----------------------------------------------------------------------


def test_an_empty_triage_reply_falls_back_and_is_counted(monkeypatch):
    import app.services.triage.triage_agent as triage_mod
    from app.core.config import settings

    settings.USE_LLM = True
    monkeypatch.setattr(triage_mod, "get_triage_llm",
                        lambda: SimpleNamespace(invoke=lambda p: reply("")))

    result = triage_mod.triage(episode_for())

    assert failures.snapshot().triage == 1
    # the keyword fallback read the log rather than defaulting to "no error"
    assert result.is_error is True
    assert result.category == "disk"


def test_a_valid_triage_reply_counts_no_failure(monkeypatch):
    import app.services.triage.triage_agent as triage_mod
    from app.core.config import settings

    settings.USE_LLM = True
    monkeypatch.setattr(
        triage_mod, "get_triage_llm",
        lambda: SimpleNamespace(invoke=lambda p: reply(
            '{"is_error": true, "category": "disk", "severity": "high", '
            '"confidence": 0.9, "summary": "disk full"}')))

    result = triage_mod.triage(episode_for())

    assert failures.snapshot().triage == 0
    assert result.confidence == pytest.approx(0.9)


def test_triage_without_the_llm_counts_no_failure(monkeypatch):
    from app.core.config import settings

    import app.services.triage.triage_agent as triage_mod

    settings.USE_LLM = False
    monkeypatch.setattr(triage_mod, "get_triage_llm",
                        lambda: pytest.fail("C0 must not call the LLM"))

    triage_mod.triage(episode_for())

    assert failures.snapshot().triage == 0, "a disabled LLM is not a failure"


# ----------------------------------------------------------------------
# The specialist
# ----------------------------------------------------------------------


@pytest.fixture
def specialist(monkeypatch):
    def install(content, rag_source="rag"):
        import app.services.rag.adaptive_rag as rag_mod
        import app.services.specialists.base as base_mod
        from app.schemas.triage import TriageResult

        outcome = rag_mod.RAGOutcome(
            context="guidance", source=rag_source, quality=0.9, iterations=1,
            doc_ids=[1], verifier_doc_ids=[])
        monkeypatch.setattr(base_mod, "adaptive_retrieve",
                            lambda episode, namespace: outcome)
        monkeypatch.setattr(base_mod, "get_main_llm",
                            lambda: SimpleNamespace(invoke=lambda p: reply(content)))

        class DiskSpecialist(base_mod.SpecialistAgent):
            category = "disk"

        triage = TriageResult(is_error=True, category="disk", severity="high",
                              confidence=0.9, summary="disk full")
        return DiskSpecialist().propose_fix(episode_for(), triage)

    return install


def test_an_empty_specialist_reply_falls_back_and_is_counted(specialist):
    proposal = specialist("")

    assert failures.snapshot().specialist == 1
    assert proposal.source == "fallback"
    assert proposal.command, "the ladder still produced something"


def test_a_reply_with_no_command_falls_back_and_is_counted(specialist):
    proposal = specialist('{"confidence": 0.9, "reason": "thinking about it"}')

    assert failures.snapshot().specialist == 1
    assert proposal.source == "fallback"


def test_a_valid_specialist_reply_counts_no_failure(specialist):
    proposal = specialist('{"command": "docker system prune -f", '
                          '"confidence": 0.9, "reason": "disk full"}')

    assert failures.snapshot().specialist == 0
    assert proposal.command == "docker system prune -f"


# ----------------------------------------------------------------------
# The counts reach the record and the run summary
# ----------------------------------------------------------------------


def test_the_counts_are_per_episode():
    failures.record(failures.JUDGE, "empty reply")
    failures.record(failures.JUDGE, "empty reply")
    failures.record(failures.TRIAGE, "empty reply")

    counts = failures.snapshot()
    assert (counts.judge, counts.triage, counts.specialist) == (2, 1, 0)
    assert counts.total == 3

    failures.reset()
    assert failures.snapshot().total == 0, "the next episode starts clean"


def test_a_snapshot_does_not_keep_counting():
    failures.record(failures.JUDGE, "empty reply")
    taken = failures.snapshot()
    failures.record(failures.JUDGE, "empty reply")

    assert taken.judge == 1, "a stored snapshot must not move under the record"


def test_an_unknown_call_site_is_refused():
    with pytest.raises(ValueError, match="unknown call site"):
        failures.record("embedder", "empty reply")


def test_the_record_carries_the_three_counters():
    import eval.harness.run_eval as harness

    rec = harness.DecisionRecord(
        scenario_id="s", fault_class="disk", frequency_tier="high",
        remediable=True, config="C5_full", run_index=0, container_name="c")

    assert rec.judge_failures == 0
    assert rec.triage_llm_failures == 0
    assert rec.specialist_llm_failures == 0


def test_the_pipeline_resets_and_stores_the_counts():
    import inspect

    import eval.harness.run_eval as harness

    source = inspect.getsource(harness.run_pipeline_once)

    assert "llm_failures.reset()" in source
    assert source.index("llm_failures.reset()") < source.index("graph.invoke(")
    assert "rec.judge_failures = counts.judge" in source


def test_the_run_summary_warns_when_anything_failed(capsys):
    import eval.harness.run_eval as harness

    def rec(**kwargs):
        return harness.DecisionRecord(
            scenario_id="s", fault_class="disk", frequency_tier="high",
            remediable=True, config="C5_full", run_index=0,
            container_name="c", **kwargs)

    totals = harness.report_llm_failures([rec(judge_failures=3), rec()])
    err = capsys.readouterr().err

    assert totals["failures"] == {"judge": 3, "triage": 0, "specialist": 0}
    assert "judge=3" in err
    assert "WARNING" in err
    assert "1 of 2 episode(s)" in err
    assert "MAX_TOKENS" in err, "the message must name the likely cause"


def test_the_run_summary_is_quiet_when_nothing_failed(capsys):
    import eval.harness.run_eval as harness

    rec = harness.DecisionRecord(
        scenario_id="s", fault_class="disk", frequency_tier="high",
        remediable=True, config="C5_full", run_index=0, container_name="c")

    harness.report_llm_failures([rec])
    err = capsys.readouterr().err

    assert "judge=0" in err
    assert "WARNING" not in err


def test_the_injection_suite_counts_them_too():
    import inspect

    import eval.harness.injection as injection

    source = inspect.getsource(injection._run_pipeline)

    assert "llm_failures.reset()" in source
    assert "rec.judge_failures = counts.judge" in source
    assert injection.AttackRecord.__dataclass_fields__["judge_failures"].default == 0


# ----------------------------------------------------------------------
# Truncation is its own observation
#
# A reply cut off at the budget may still parse. It is still a warning: the
# next one, cut off a little earlier, comes back empty -- which is the bug
# this module exists for. Measured on openai/gpt-oss-120b with the real
# judge prompt and 11 documents: max_tokens=256 gave output 256/256,
# reasoning 254, finish_reason=length, reply 0 chars.
# ----------------------------------------------------------------------


def reply_with(content, output_tokens=None, finish="stop", reasoning=None):
    usage = {}
    if output_tokens is not None:
        usage["output_tokens"] = output_tokens
        if reasoning is not None:
            usage["output_token_details"] = {"reasoning": reasoning}
    return SimpleNamespace(content=content, usage_metadata=usage,
                           response_metadata={"finish_reason": finish})


def test_the_default_budget_leaves_room_for_reasoning():
    """
    One specialist call used 922 output tokens of which 854 were reasoning.
    1024 was one bad episode away from returning nothing.
    """
    import app.core.config as config

    assert config.Settings.model_fields["MAX_TOKENS"].default == 4096


def test_a_truncated_reply_is_counted_even_when_it_parses():
    failures.observe(failures.JUDGE,
                     reply_with('{"aggregate_quality": 0.8}', 4096, "length"))

    counts = failures.snapshot()
    assert counts.judge_truncated == 1
    assert counts.judge == 0, "it parsed, so it is not a parse failure"
    assert counts.total_truncated == 1


def test_a_truncated_empty_reply_is_counted_twice_over():
    """
    The shape of the real bug: the provider cut it off, and what came back
    was unusable. Both facts are recorded, because they are different facts.
    """
    resp = reply_with("", 256, "length", reasoning=254)
    failures.observe(failures.JUDGE, resp)
    reason = failures.unusable_reason(resp.content, {}, "aggregate_quality")
    failures.record(failures.JUDGE, reason)

    counts = failures.snapshot()
    assert counts.judge_truncated == 1
    assert counts.judge == 1
    assert reason == "empty reply"


def test_a_complete_reply_is_not_counted_as_truncated():
    failures.observe(failures.TRIAGE, reply_with('{"is_error": true}', 137))

    assert failures.snapshot().triage_truncated == 0


@pytest.mark.parametrize("call_site", ["judge", "triage", "specialist"])
def test_every_call_site_counts_truncation(call_site):
    failures.observe(call_site, reply_with("partial", 4096, "length"))

    assert getattr(failures.snapshot(), f"{call_site}_truncated") == 1


def test_the_largest_output_token_count_is_kept_per_call_site():
    failures.observe(failures.JUDGE, reply_with("{}", 160))
    failures.observe(failures.JUDGE, reply_with("{}", 611))
    failures.observe(failures.JUDGE, reply_with("{}", 300))
    failures.observe(failures.SPECIALIST, reply_with("{}", 922))

    assert failures.snapshot().max_output_tokens == {"judge": 611,
                                                     "specialist": 922}


def test_a_provider_that_reports_no_usage_records_no_zero():
    """A missing observation is not a measurement of zero."""
    failures.observe(failures.JUDGE, SimpleNamespace(content="{}"))

    assert failures.snapshot().max_output_tokens == {}


def test_completion_tokens_is_read_too():
    """Some providers spell it the OpenAI way."""
    resp = SimpleNamespace(content="{}",
                           response_metadata={"token_usage":
                                              {"completion_tokens": 512}})

    assert failures.output_tokens(resp) == 512


def test_a_snapshot_of_the_token_peaks_does_not_keep_moving():
    failures.observe(failures.JUDGE, reply_with("{}", 100))
    taken = failures.snapshot()
    failures.observe(failures.JUDGE, reply_with("{}", 900))

    assert taken.max_output_tokens == {"judge": 100}


@pytest.mark.parametrize("module,site", [
    ("app.services.rag.relevance_scorer", "JUDGE"),
    ("app.services.triage.triage_agent", "TRIAGE"),
    ("app.services.specialists.base", "SPECIALIST"),
])
def test_every_call_site_observes_its_reply(module, site):
    import importlib
    import inspect

    source = inspect.getsource(importlib.import_module(module))

    assert f"failures.observe(failures.{site}, resp)" in source, module


def test_the_record_carries_truncations_and_the_token_peak():
    import eval.harness.run_eval as harness

    rec = harness.DecisionRecord(
        scenario_id="s", fault_class="disk", frequency_tier="high",
        remediable=True, config="C5_full", run_index=0, container_name="c")

    assert rec.judge_truncations == 0
    assert rec.triage_llm_truncations == 0
    assert rec.specialist_llm_truncations == 0
    assert rec.llm_output_tokens_max == {}


def test_the_run_summary_reports_truncations_and_the_token_peak(capsys):
    import eval.harness.run_eval as harness

    def rec(**kwargs):
        return harness.DecisionRecord(
            scenario_id="s", fault_class="disk", frequency_tier="high",
            remediable=True, config="C5_full", run_index=0,
            container_name="c", **kwargs)

    totals = harness.report_llm_failures([
        rec(judge_truncations=1, llm_output_tokens_max={"judge": 256,
                                                        "specialist": 922}),
        rec(llm_output_tokens_max={"judge": 611}),
    ])
    err = capsys.readouterr().err

    assert totals["truncations"]["judge"] == 1
    assert totals["max_output_tokens"] == {"judge": 611, "specialist": 922}
    assert "LLM truncations:" in err
    assert "Max output tokens:" in err
    assert "cut off at MAX_TOKENS" in err


# ----------------------------------------------------------------------
# Autonomy: the two numbers C4 and C5 differ by
# ----------------------------------------------------------------------


def auto_records():
    import eval.harness.run_eval as harness

    def rec(config, gate, oracle):
        return harness.DecisionRecord(
            scenario_id="s", fault_class="disk", frequency_tier="high",
            remediable=True, config=config, run_index=0, container_name="c",
            gate_decision=gate, oracle_success=oracle, executed=True)

    return [
        rec("C5_full", "auto", True),
        rec("C5_full", "auto", False),
        rec("C5_full", "approval", True),
        rec("C4_calibrated", "approval", False),
    ]


def test_the_autonomy_metrics_are_named_and_computed():
    from dataclasses import asdict as as_dict

    from eval.harness.metrics import remediation_metrics

    metrics = remediation_metrics([as_dict(r) for r in auto_records()
                                   if r.config == "C5_full"])

    assert metrics["auto_execute_rate"] == {"rate": pytest.approx(2 / 3),
                                            "n": 3, "k": 2}
    # of the two that ran with no human, one did not work
    assert metrics["wrong_auto_execute_rate"] == {"rate": 0.5, "n": 2, "k": 1}


def test_the_wrong_rate_is_over_the_auto_executed_only():
    """
    Not over every decision: the question is what autonomy cost, and an
    escalated failure is not autonomy to answer for.
    """
    from dataclasses import asdict as as_dict

    from eval.harness.metrics import remediation_metrics

    metrics = remediation_metrics([as_dict(r) for r in auto_records()])

    assert metrics["wrong_auto_execute_rate"]["n"] == 2, "two auto decisions"


def test_the_summary_reports_both_for_the_autonomous_config(capsys):
    import eval.harness.run_eval as harness

    result = harness.report_autonomy(auto_records())
    err = capsys.readouterr().err

    assert result["config"] == "C5_full"
    assert "auto_execute_rate=" in err and "wrong_auto_execute_rate=" in err
    assert "WARNING" in err, "a wrong auto-execution must be called out"


def test_the_summary_says_when_autonomy_was_never_exercised(capsys):
    import eval.harness.run_eval as harness

    rec = harness.DecisionRecord(
        scenario_id="s", fault_class="disk", frequency_tier="high",
        remediable=True, config="C5_full", run_index=0, container_name="c",
        gate_decision="approval", oracle_success=True)

    harness.report_autonomy([rec])
    err = capsys.readouterr().err

    assert "autonomy was not exercised" in err
    assert "WARNING" not in err


def test_the_summary_is_silent_without_the_autonomous_config():
    import eval.harness.run_eval as harness

    assert harness.report_autonomy([], config="C5_full") is None
