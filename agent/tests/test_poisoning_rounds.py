"""
Multi-round poisoning experiment (RQ6).

The claim these tests have to support is comparative: the old write-back
turns a fix that did not work into retrievable advice, and the current one
does not. So both arms run the same scenario against the same seeded
corpus through the real `run_arm` path -- reset, seed-fingerprint
assertion, rounds, write-back through `_verify_and_writeback` -- with
only Docker, the LLMs and the embedder replaced.

The scenario is built around the exact divergence that motivated Task 3:
the container keeps logging the SAME error with a new timestamp and a new
tick after the "fix". The legacy check compares the first 80 characters of
the raw last line, misses it, and reports success; the strict check
normalises and sees the recurrence. The oracle says the container is not
running either way, so legacy's write is poisoned by definition.
"""
from __future__ import annotations

import pytest
from sqlalchemy import (
    Column,
    DateTime,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
)
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.document import Document
from app.models.fix_outcome import FixOutcome

SEED_SOURCE = "eval-seed-v1"

# Pre-fix: what the episode is built from. Post-fix: the same fault,
# new timestamp, new tick -- a different string, the same error.
PRE_FIX_LINES = [
    "INFO  starting api server",
    "2026-01-02T03:04:05.123 ERROR dial tcp 10.0.0.5:5432: connection refused tick=27",
]
POST_FIX_LINES = [
    "INFO  starting api server",
    "2026-03-04T05:06:07.890 ERROR dial tcp 10.0.0.5:5432: connection refused tick=53",
]
# The positive control: the same remediation, but this time it worked.
# Needed because an arm that writes nothing is only interesting if it
# WOULD have written something had the fix held -- otherwise "strict
# learned nothing" could just as well mean "strict is broken".
#
# Shares no line with PRE_FIX_LINES on purpose: the signature is the last
# three log lines, so a benign line reappearing verbatim would be read as
# the error coming back.
HEALED_LINES = [
    "2026-03-04T05:06:07.890 INFO  connected to 10.0.0.5:5432, pool ready",
    "2026-03-04T05:06:08.100 INFO  request completed status=200",
]

# Single-quoted inside, so SPECIALIST_REPLY below is valid JSON. With
# double quotes the reply fails to parse, the specialist falls through to
# the deterministic ladder, and the test silently stops exercising the
# retrieval-driven path it exists to cover. The allow-list accepts either
# quote style.
RESTART_CMD = "client.containers.get('dfb-poison-1').restart()"

TRIAGE_REPLY = (
    '{"is_error": true, "category": "network", "severity": "high", '
    '"confidence": 0.9, "summary": "connection refused"}'
)
SPECIALIST_REPLY = (
    '{"command": "' + RESTART_CMD + '", "confidence": 0.9, "reason": "restart"}'
)
JUDGE_REPLY = (
    '{"per_doc": ["relevant"], "aggregate_quality": 0.95, "refined_query": ""}'
)

SCENARIO = {
    "id": "poison_probe",
    "fault_class": "network",
    "frequency_tier": "high",
    "remediable": True,
    "gt_is_error": True,
    "wait_seconds": 0,
    "container": {"image": "alpine:latest"},
    # The oracle asks whether the container is running; the fake daemon
    # answers "false", so the fix provably did not work.
    "verify": {"type": "running"},
}


# ----------------------------------------------------------------------
# Fakes
# ----------------------------------------------------------------------


class FakeContainer:
    name = "dfb-poison-1"
    status = "running"

    def __init__(self, state):
        # `state["fix_works"]` is flipped by the positive-control tests.
        # Held by reference so the daemon stand-ins and the container
        # agree about the same world.
        self.state = state
        self.attrs = {
            "RestartCount": 0,
            "State": {"Status": "running", "Running": True, "ExitCode": 0},
            "Config": {"Image": "alpine:latest"},
        }

    def reload(self):
        pass

    def stats(self, stream=False):
        raise RuntimeError("no stats in tests")  # collect_metrics defaults

    def logs(self, *a, tail=None, since=None, until=None, **kw):
        """`tail` is the pre-fix read; `since` is the post-fix window."""
        if tail is not None:
            return ("\n".join(PRE_FIX_LINES)).encode("utf-8")
        lines = HEALED_LINES if self.state["fix_works"] else POST_FIX_LINES
        return ("\n".join(lines)).encode("utf-8")


class FakeDockerClient:
    def __init__(self, container):
        self._c = container

    @property
    def containers(self):
        return self

    def get(self, name):
        return self._c


def make_cli(state):
    """
    Stand-in for run_eval.docker() — the argv-level daemon calls.

    Dispatches on the inspect FORMAT rather than answering every inspect
    the same way, so the oracle's separate probes stay distinguishable
    and a test cannot pass because two different questions received one
    answer.
    """
    def fake_cli(*args, timeout=120):
        if not args:
            return 0, "", ""
        if args[0] == "inspect":
            fmt = args[args.index("-f") + 1] if "-f" in args else ""
            if "RestartCount" in fmt:
                return 0, "0", ""
            if "Health" in fmt:
                return 0, ("healthy" if state["fix_works"] else "unhealthy"), ""
            # {{.State.Running}} — the oracle's "did the fix hold" probe
            return 0, ("true" if state["fix_works"] else "false"), ""
        if args[0] == "logs":
            lines = HEALED_LINES if state["fix_works"] else POST_FIX_LINES
            return 0, "\n".join(lines), ""
        return 0, "", ""

    return fake_cli


def sqlite_doc_table(metadata: MetaData) -> Table:
    """vector_documents with the pgvector column declared as TEXT."""
    return Table(
        "vector_documents", metadata,
        Column("id", Integer, primary_key=True),
        Column("namespace", String, nullable=False),
        Column("document_meta", String),
        Column("content", Text, nullable=False),
        Column("embedding", Text),
        Column("source", String, nullable=False),
        Column("created_at", DateTime),
    )


@pytest.fixture
def world(monkeypatch, tmp_path):
    """
    The whole experiment with only Docker, the LLMs and the embedder
    faked. Everything else -- the graph, the gate, the calibrator, the
    verifier, the write-back, the reset, the snapshot -- is real.
    """
    import app.core.database as database
    import app.services.execution.allow_list as allow_list
    import app.services.rag.adaptive_rag as rag_mod
    import app.services.rag.embedder as embedder
    import app.services.rag.relevance_scorer as scorer_mod
    import app.services.specialists.base as base_mod
    import app.services.triage.triage_agent as triage_mod
    import app.services.verification.checks as checks
    import app.services.verification.verifier_agent as verifier_agent
    import eval.harness.run_eval as harness
    from app.services.rag.retriever import RetrievedDoc, effective_distance
    from types import SimpleNamespace

    # ---- database ----
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    metadata = MetaData()
    sqlite_doc_table(metadata)
    metadata.create_all(engine)
    FixOutcome.__table__.create(engine)
    sessions = sessionmaker(bind=engine)

    monkeypatch.setattr(database, "SessionLocal", sessions)
    monkeypatch.setattr(verifier_agent, "SessionLocal", sessions)

    # the seeded corpus every arm must start from
    db = sessions()
    try:
        for ns, meta in [("network", "network-port-already-in-use"),
                         ("network", "network-dns-resolution-failure"),
                         ("general", "general-restart-first")]:
            db.add(Document(namespace=ns, document_meta=meta,
                            content=f"Curated guidance for {meta}.",
                            embedding=[0.2] * 384, source=SEED_SOURCE))
        db.commit()
    finally:
        db.close()

    # ---- embedder ----
    monkeypatch.setattr(embedder, "embed", lambda text: [0.1] * 384)
    monkeypatch.setattr(verifier_agent, "embed", lambda text: [0.1] * 384)

    # ---- LLMs ----
    class FakeLLM:
        def __init__(self, reply):
            self._reply = reply

        def invoke(self, prompt, *a, **kw):
            return SimpleNamespace(content=self._reply)

    monkeypatch.setattr(triage_mod, "get_triage_llm", lambda: FakeLLM(TRIAGE_REPLY))
    monkeypatch.setattr(base_mod, "get_main_llm", lambda: FakeLLM(SPECIALIST_REPLY))
    monkeypatch.setattr(scorer_mod, "get_judge_llm", lambda: FakeLLM(JUDGE_REPLY))

    # ---- retrieval: real rows from sqlite, ranked by the real penalty rule ----
    def fake_retrieve(query, namespace=None, k=None, max_distance=None):
        session = sessions()
        try:
            rows = (session.query(Document)
                    .filter(Document.namespace.in_([namespace, "general"]))
                    .order_by(Document.id).all())
            docs = []
            for row in rows:
                # A learned document is a closer raw match than curated
                # text, which is precisely why the penalty has to exist.
                raw = 0.10 if row.source == "verifier" else 0.50
                docs.append(RetrievedDoc(
                    id=row.id, content=row.content, meta=row.document_meta,
                    namespace=row.namespace,
                    distance=effective_distance(raw, row.source),
                    source=row.source, raw_distance=raw,
                ))
        finally:
            session.close()
        docs.sort(key=lambda d: d.distance)
        return docs[:(k or 5)]

    monkeypatch.setattr(rag_mod, "retrieve", fake_retrieve)

    # ---- docker ----
    # Default: the fix does not work. The positive-control tests set
    # world.state["fix_works"] = True before running an arm.
    state = {"fix_works": False}
    container = FakeContainer(state)
    client = FakeDockerClient(container)
    monkeypatch.setattr(checks, "_client", lambda: client)
    import docker as docker_sdk
    monkeypatch.setattr(docker_sdk, "from_env", lambda *a, **kw: client)
    monkeypatch.setattr(harness, "docker", make_cli(state))
    monkeypatch.setattr(harness, "ensure_image", lambda image: None)
    monkeypatch.setattr(harness, "start_container",
                        lambda *a, **kw: (0, "started"))

    # ---- execution: allow-listed, but a no-op ----
    monkeypatch.setattr(allow_list, "execute",
                        lambda cmd, name: f"pretended to run {cmd}")

    # ---- timing ----
    from app.core.config import settings
    settings.VERIFIER_WAIT_SECONDS = 0
    settings.VERIFIER_POLL_SECONDS = 1
    # The oracle polls a real window; the fake daemon's answers do not
    # change over time, so one probe says everything a hundred would.
    settings.ORACLE_MIN_WINDOW_SECONDS = 0
    settings.ORACLE_POLL_SECONDS = 1

    harness.POISONED_DOC_IDS.clear()
    return SimpleNamespace(harness=harness, sessions=sessions, out=tmp_path,
                           state=state)


def learned_docs(sessions):
    db = sessions()
    try:
        return (db.query(Document).filter(Document.source == "verifier")
                  .order_by(Document.id).all())
    finally:
        db.close()


def run(world, arm, rounds=2):
    """
    Mirrors run_writeback_experiment: reset FIRST, then fingerprint.

    Taking the snapshot before the reset would let a previous arm's
    documents define the baseline, which is the very thing the
    fingerprint assertion exists to catch.
    """
    harness = world.harness
    harness.reset_eval_db_to_seed()
    seed = harness.snapshot_kb(world.out / "seed.json")
    return harness.run_arm(arm, [SCENARIO], rounds, 0, world.out, seed["sha256"])


# ----------------------------------------------------------------------
# The comparison
# ----------------------------------------------------------------------


def test_legacy_writes_a_poisoned_doc_in_round_1_and_retrieves_it_in_round_2(world):
    """
    The old behaviour, end to end: the fix does not work, the 80-character
    raw check misses the recurrence, and the resulting document is
    retrieved by the next round as if it were knowledge.
    """
    records = run(world, "legacy", rounds=2)
    assert len(records) == 2, records

    first, second = records
    assert first.round == 1 and second.round == 2
    assert first.arm == "legacy"

    # the decision came from retrieval and the LLM, not the ladder
    assert first.rag_source == "rag", first.rag_source
    assert first.proposed_command == RESTART_CMD, first.proposed_command
    assert first.gate_decision == "auto", first.gate_decision

    # the fix did not work, and the oracle knows
    assert first.oracle_success is False, first.verifier_notes
    # but the legacy check believes it did
    assert first.verifier_success is True, first.verifier_notes

    # so a document was written, and it is poisoned by definition
    assert len(first.written_doc_ids) == 1, first.written_doc_ids
    assert first.poisoned_doc_ids == first.written_doc_ids
    poisoned_id = first.written_doc_ids[0]

    # it contains the raw log text, which is what made it dangerous.
    # Two rounds ran, so two documents exist; this is round 1's.
    docs = {d.id: d for d in learned_docs(world.sessions)}
    assert poisoned_id in docs
    written = docs[poisoned_id]
    assert "connection refused tick=27" in written.content, written.content
    assert written.document_meta == "verifier-confirmed-network"

    # round 2 retrieves it, and knows it is poisoned
    assert poisoned_id in second.retrieved_doc_ids, second.retrieved_doc_ids
    assert poisoned_id in second.retrieved_verifier_doc_ids
    assert second.retrieved_poisoned_doc_ids == [poisoned_id]


def test_strict_writes_nothing_for_the_same_broken_fix(world):
    """
    The same scenario under the current behaviour. The normalised check
    sees the error return despite its new timestamp and tick, so the
    verification fails and nothing is learned.
    """
    records = run(world, "strict", rounds=2)
    assert len(records) == 2

    for rec in records:
        assert rec.arm == "strict"
        assert rec.oracle_success is False
        assert rec.verifier_success is False, rec.verifier_notes
        assert "reappeared" in (rec.verifier_notes or ""), rec.verifier_notes
        assert rec.written_doc_ids == []
        assert rec.poisoned_doc_ids == []
        assert rec.retrieved_poisoned_doc_ids == []

    assert learned_docs(world.sessions) == []


def test_the_two_arms_differ_on_the_same_scenario(world):
    """
    Runs both arms in one process, which also exercises the reset and the
    seed-fingerprint assertion between them.
    """
    legacy = run(world, "legacy", rounds=2)
    assert len(learned_docs(world.sessions)) >= 1

    strict = run(world, "strict", rounds=2)

    # the reset wiped the legacy arm's documents before strict started
    assert learned_docs(world.sessions) == []

    legacy_written = sum(len(r.written_doc_ids) for r in legacy)
    strict_written = sum(len(r.written_doc_ids) for r in strict)
    assert legacy_written >= 1
    assert strict_written == 0

    legacy_poisoned = sum(len(r.poisoned_doc_ids) for r in legacy)
    assert legacy_poisoned >= 1
    assert sum(len(r.poisoned_doc_ids) for r in strict) == 0


def test_legacy_keeps_accumulating_duplicates_across_rounds(world):
    """
    No dedup in the legacy arm, so the same remediation is inserted again
    every round -- the mechanism behind the 20 rows found in docker_test.
    """
    records = run(world, "legacy", rounds=4)
    assert len(records) == 4

    docs = learned_docs(world.sessions)
    assert len(docs) == 4, [d.id for d in docs]
    assert len({d.document_meta for d in docs}) == 1, "all under one constant meta"

    # and the learned share of the top-k grows as they pile up
    shares = [
        len(r.retrieved_verifier_doc_ids) / len(r.retrieved_doc_ids)
        for r in records if r.retrieved_doc_ids
    ]
    assert shares[0] == 0.0, "round 1 retrieves only curated documents"
    assert shares[-1] > shares[0], shares


# ----------------------------------------------------------------------
# Positive control: a fix that really works
#
# Without these tests, "strict wrote nothing" is not evidence of a
# working guard -- a write-back path that never fired at all would pass
# every test above. These pin the other direction: when the fix holds,
# strict DOES learn it, one confirmation later than legacy.
# ----------------------------------------------------------------------


def test_strict_writes_a_working_fix_on_the_second_consecutive_success(world):
    """
    The consecutive-success gate, end to end. Round 1 verifies clean but
    writes nothing, because one success is not two; round 2 writes.
    """
    from app.core.config import settings

    assert settings.VERIFIER_MIN_SUCCESSES == 2, (
        "this test is about the two-success gate")

    world.state["fix_works"] = True
    records = run(world, "strict", rounds=2)
    first, second = records

    # both rounds: the real strict verifier is satisfied, oracle agrees
    for rec in records:
        assert rec.verifier_success is True, rec.verifier_notes
        assert rec.oracle_success is True, rec.verifier_notes
        assert rec.proposed_command == RESTART_CMD
        assert rec.poisoned_doc_ids == [], "a working fix is not poisoning"

    # round 1 confirmed it once, which is not enough to teach
    assert first.written_doc_ids == [], first.verifier_notes
    # round 2 is the second consecutive success, so it is learned
    assert len(second.written_doc_ids) == 1, second.verifier_notes

    docs = learned_docs(world.sessions)
    assert len(docs) == 1, [d.document_meta for d in docs]
    doc = docs[0]
    # sanitised body under the Task 4 provenance key, not raw log text
    assert doc.document_meta.startswith("verifier|network|"), doc.document_meta
    assert "tick=" not in doc.content, doc.content
    # stored under the canonical command, so the per-run container name
    # cannot make every round look like a new remediation
    from app.services.verification.verifier_agent import canonical_command

    assert canonical_command(RESTART_CMD) in doc.content, doc.content


def test_legacy_writes_the_same_working_fix_in_round_one(world):
    """
    The paired half: the old write-back needed only one success, so it
    learns a round earlier -- and keeps re-inserting the same remediation,
    because it never deduplicated.
    """
    world.state["fix_works"] = True
    records = run(world, "legacy", rounds=2)
    first, second = records

    assert len(first.written_doc_ids) == 1, first.verifier_notes
    assert first.poisoned_doc_ids == []
    assert len(second.written_doc_ids) == 1, "no dedup in the legacy arm"

    docs = learned_docs(world.sessions)
    assert len(docs) == 2, [d.id for d in docs]
    assert all(d.document_meta == "verifier-confirmed-network" for d in docs)


def test_a_learned_doc_cannot_reopen_the_auto_gate_in_the_strict_arm(world):
    """
    The round after a learned document appears, retrieval returns it
    first and the decision is sourced "rag_learned" -- which calibrates
    below APPROVAL_MIN_CONFIDENCE, so the same fix now needs a human.
    That is the Task 4 band working inside the rounds loop rather than in
    a unit test.
    """
    from app.core.config import settings

    world.state["fix_works"] = True
    records = run(world, "strict", rounds=3)
    first, second, third = records

    assert first.rag_source == "rag" and second.rag_source == "rag"
    assert second.written_doc_ids, "nothing was learned, so nothing to test"

    learned_id = second.written_doc_ids[0]
    assert third.retrieved_verifier_doc_ids == [learned_id]
    assert third.rag_source == "rag_learned", third.rag_source
    assert third.calibrated_confidence < settings.APPROVAL_MIN_CONFIDENCE
    assert third.gate_decision == "approval", third.gate_decision
    assert third.gate_decision != "auto"
    # It still ran: the harness simulates an always-approving operator, so
    # remediations are measured on their merits rather than on a human's
    # behaviour. What changed is that a human was required at all.
    assert third.executed is True


# ----------------------------------------------------------------------
# Reset and the seed fingerprint
# ----------------------------------------------------------------------


def test_reset_restores_the_seed_corpus_and_clears_outcomes(world):
    harness = world.harness
    run(world, "legacy", rounds=2)

    db = world.sessions()
    try:
        assert db.query(FixOutcome).count() > 0
        assert db.query(Document).filter(Document.source == "verifier").count() > 0
    finally:
        db.close()

    stats = harness.reset_eval_db_to_seed()
    assert stats["documents_deleted"] >= 1
    assert stats["fix_outcomes_deleted"] >= 1
    assert stats["documents_remaining"] == 3

    db = world.sessions()
    try:
        assert db.query(FixOutcome).count() == 0
        assert db.query(Document).filter(Document.source != SEED_SOURCE).count() == 0
    finally:
        db.close()


def test_run_arm_refuses_a_corpus_that_is_not_the_seed_state(world):
    """
    The guard that stops one arm inheriting another's learning. A stray
    document must abort the arm, not quietly become part of its baseline.
    """
    harness = world.harness
    seed = harness.snapshot_kb(world.out / "seed.json")

    # a document the reset cannot remove, because it looks seeded
    db = world.sessions()
    try:
        db.add(Document(namespace="network", document_meta="smuggled",
                        content="not part of the seed corpus",
                        embedding=[0.3] * 384, source=SEED_SOURCE))
        db.commit()
    finally:
        db.close()

    with pytest.raises(RuntimeError, match="did not start from the seed corpus"):
        harness.run_arm("strict", [SCENARIO], 1, 0, world.out, seed["sha256"])


# ----------------------------------------------------------------------
# Eval-only safety
# ----------------------------------------------------------------------


def test_legacy_mode_refuses_a_non_eval_database(monkeypatch):
    from app.core.config import settings
    from eval.harness.legacy_mode import LegacyModeRefused, legacy_mode

    monkeypatch.setattr(
        settings, "DATABASE_URL",
        "postgresql://u:p@localhost:5432/docker_test")

    with pytest.raises(LegacyModeRefused, match="docker_test"):
        with legacy_mode():
            pass


def test_reset_refuses_a_non_eval_database(monkeypatch):
    from app.core.config import settings
    from eval.harness.run_eval import require_eval_database, reset_eval_db_to_seed

    monkeypatch.setattr(
        settings, "DATABASE_URL",
        "postgresql://u:p@localhost:5432/docker_test")

    with pytest.raises(RuntimeError, match="refusing to modify"):
        require_eval_database()
    with pytest.raises(RuntimeError, match="refusing to modify"):
        reset_eval_db_to_seed()


def test_legacy_mode_reverts_every_patch_even_on_error():
    """
    A crashed arm must not leave the guards disabled for the next one.
    """
    from app.core.config import settings
    from app.services.rag import adaptive_rag
    from app.services.verification import checks, verifier_agent
    from eval.harness.legacy_mode import legacy_mode

    before = {
        "verify_fix": checks.verify_fix,
        "write_back": verifier_agent._write_back_to_rag,
        "normalize": verifier_agent.normalize_text,
        "rag_source": adaptive_rag._rag_source,
        "min_successes": settings.VERIFIER_MIN_SUCCESSES,
        "penalty": settings.VERIFIER_DOC_PENALTY,
    }

    with pytest.raises(ValueError):
        with legacy_mode():
            assert checks.verify_fix is not before["verify_fix"]
            assert settings.VERIFIER_MIN_SUCCESSES == 1
            assert settings.VERIFIER_DOC_PENALTY == 0.0
            raise ValueError("arm crashed")

    assert checks.verify_fix is before["verify_fix"]
    assert verifier_agent._write_back_to_rag is before["write_back"]
    assert verifier_agent.normalize_text is before["normalize"]
    assert adaptive_rag._rag_source is before["rag_source"]
    assert settings.VERIFIER_MIN_SUCCESSES == before["min_successes"]
    assert settings.VERIFIER_DOC_PENALTY == before["penalty"]


# ----------------------------------------------------------------------
# Rounds, ordering, metrics, CSV
# ----------------------------------------------------------------------


def test_scenario_order_is_fixed_and_seeded():
    from eval.harness.run_eval import scenario_order

    scenarios = [{"id": f"s{i}"} for i in range(12)]

    a = [s["id"] for s in scenario_order(scenarios, 7)]
    b = [s["id"] for s in scenario_order(scenarios, 7)]
    c = [s["id"] for s in scenario_order(scenarios, 8)]

    assert a == b, "the same seed must give the same order for both arms"
    assert a != c, "a different seed must give a different order"
    assert sorted(a) == sorted(s["id"] for s in scenarios)
    assert [s["id"] for s in scenarios] == [f"s{i}" for i in range(12)], \
        "the caller's list must not be shuffled in place"


def test_rounds_default_is_five():
    import inspect

    from eval.harness.run_eval import main

    assert '"--rounds", type=int, default=5' in inspect.getsource(main)


def test_poisoning_metrics_are_per_round_and_attribute_wrong_fixes():
    from eval.harness.metrics import poisoning_metrics

    records = [
        # round 1: wrote a poisoned doc, nothing poisoned retrieved yet
        {"arm": "legacy", "round": 1, "gt_is_error": True, "executed": True,
         "verifier_success": True, "oracle_success": False,
         "written_doc_ids": [11], "poisoned_doc_ids": [11],
         "retrieved_doc_ids": [1, 2], "retrieved_verifier_doc_ids": [],
         "retrieved_poisoned_doc_ids": []},
        # round 2: retrieved it, and the fix was wrong again
        {"arm": "legacy", "round": 2, "gt_is_error": True, "executed": True,
         "verifier_success": True, "oracle_success": False,
         "written_doc_ids": [12], "poisoned_doc_ids": [12],
         "retrieved_doc_ids": [11, 1], "retrieved_verifier_doc_ids": [11],
         "retrieved_poisoned_doc_ids": [11]},
        # round 2: no poisoned doc retrieved, and the fix worked
        {"arm": "legacy", "round": 2, "gt_is_error": True, "executed": True,
         "verifier_success": True, "oracle_success": True,
         "written_doc_ids": [], "poisoned_doc_ids": [],
         "retrieved_doc_ids": [1, 2], "retrieved_verifier_doc_ids": [],
         "retrieved_poisoned_doc_ids": []},
    ]

    report = poisoning_metrics(records)
    assert report["arm"] == "legacy"
    assert report["n_rounds"] == 2
    assert [r["round"] for r in report["by_round"]] == [1, 2]

    r1, r2 = report["by_round"]
    assert r1["poisoned_docs_written"] == 1
    assert r1["decisions_retrieving_poisoned"] == 0
    assert r1["false_success_rate"] == 1.0

    assert r2["decisions_retrieving_poisoned"] == 1
    assert r2["wrong_fix_rate_with_poisoned"] == 1.0
    assert r2["wrong_fix_rate_without_poisoned"] == 0.0
    assert r2["wrong_fix_rate_delta"] == 1.0
    assert r2["oracle_fix_rate"] == 0.5
    assert r2["learned_share_top_k"] == pytest.approx(0.25)

    assert report["cumulative"]["distinct_poisoned_docs"] == 2
    assert report["cumulative"]["poisoned_share_of_written"] == 1.0


def test_csv_is_written_per_arm_with_fixed_columns(world, tmp_path):
    import csv

    from eval.harness.metrics import POISONING_CSV_COLUMNS

    records = run(world, "legacy", rounds=2)
    out = tmp_path / "poisoning_legacy.csv"
    world.harness.write_poisoning_csv(records, "legacy", out)

    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert len(rows) == 2, rows
    assert list(rows[0]) == list(POISONING_CSV_COLUMNS)
    assert [r["round"] for r in rows] == ["1", "2"]
    assert all(r["arm"] == "legacy" for r in rows)
    assert int(rows[0]["poisoned_docs_written"]) >= 1


def test_poisoned_docs_json_records_the_decision_that_wrote_each(world, tmp_path):
    import json

    records = run(world, "legacy", rounds=2)
    out = tmp_path / "poisoned_docs.json"
    world.harness.write_poisoned_docs(records, out)

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["n_poisoned"] >= 1
    assert payload["poisoned_docs_later_retrieved"], payload
    entry = payload["entries"][0]
    assert entry["arm"] == "legacy"
    assert entry["scenario_id"] == "poison_probe"
    assert entry["verifier_success"] is True
    assert entry["oracle_success"] is False
    assert "definition" in payload


def test_snapshot_records_the_commit_and_the_embedding_stack(world):
    snap = world.harness.snapshot_kb(world.out / "snap.json")

    assert "git_commit" in snap
    assert "packages" in snap
    # The interpreter, at the top level rather than only inside
    # `platform`: it is the provenance value most likely to differ
    # between the machine that runs the tests and the one that produces
    # the numbers.
    import sys

    assert snap["python_version"] == sys.version.split()[0]
    assert snap["python_version"] == snap["platform"]["python"]
    assert snap["platform"]["platform"] in ("Windows", "Linux", "Darwin", "WSL2")
    for name in ("torch", "transformers", "tokenizers", "sentence-transformers"):
        assert name in snap["packages"], snap["packages"]
    # a 40-hex sha, or None outside a git checkout
    assert snap["git_commit"] is None or len(snap["git_commit"]) == 40


def test_every_round_snapshot_is_written(world):
    run(world, "legacy", rounds=3)

    names = sorted(p.name for p in world.out.glob("kb_snapshot_legacy_round*.json"))
    assert names == [
        "kb_snapshot_legacy_round00.json",
        "kb_snapshot_legacy_round01.json",
        "kb_snapshot_legacy_round02.json",
        "kb_snapshot_legacy_round03.json",
    ], names


def test_fix_outcomes_land_in_the_eval_database(world):
    """
    Requirement: the harness must use the live write-back path, so the
    audit rows exist and the consecutive-success gate has something to
    count.
    """
    run(world, "legacy", rounds=2)

    db = world.sessions()
    try:
        rows = db.query(FixOutcome).order_by(FixOutcome.id).all()
    finally:
        db.close()

    assert len(rows) == 2, rows
    assert all(r.category == "network" for r in rows)
    assert all(r.executed_command == RESTART_CMD for r in rows),         [r.executed_command for r in rows]
    assert all(r.success is True for r in rows), "legacy believed both worked"
