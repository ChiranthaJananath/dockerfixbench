"""
Retrieval provenance.

`retrieved_doc_ids` answers one question: which documents was this decision
looking at. It only has to be right when the answer is inconvenient -- when
the retrieved documents were judged irrelevant and the decision fell
through to the web or to the deterministic ladder. Those documents were
still retrieved, still scored, and still in front of the model, so a claim
that a poisoned document influenced nothing has to be made against the
real list rather than an empty one.

The adaptive path dropped the ids on both of those exits. In the WSL smoke
run that made `retrieved_doc_ids` empty on all 20 records -- every decision
ended in the ladder -- so "decisions that retrieved a poisoned document"
read 0 by construction, which is exactly the kind of zero this evaluation
exists to stop reporting.
"""
from __future__ import annotations

from dataclasses import dataclass

import pytest

import app.services.rag.adaptive_rag as rag


@dataclass
class FakeDoc:
    id: int
    content: str = "guidance"
    meta: str = "m"
    namespace: str = "oom"
    distance: float = 0.3
    source: str = "eval-seed-v1"
    raw_distance: float = 0.3
    penalty: float = 0.0

    @property
    def is_learned(self) -> bool:
        return self.source == "verifier"


@dataclass
class FakeVerdict:
    quality: float
    refined_query: str = ""
    per_doc: tuple = ()


def episode_for(line: str = "ERROR out of memory"):
    from datetime import datetime, timezone

    from app.schemas.episode import (ContainerMetrics, ContainerState,
                                     LogEpisode)

    now = datetime.now(timezone.utc)
    return LogEpisode(
        container_name="dfb-oom-001-aaaa", window_start=now, window_end=now,
        lines=["INFO booting", line], metrics=ContainerMetrics(),
        state=ContainerState(status="exited", exit_code=137),
    )


@pytest.fixture
def world(monkeypatch):
    """
    Drives adaptive_retrieve with scripted retrieval, scoring and web
    search. Everything else -- the loop, the thresholds, the provenance --
    is the real thing.
    """
    def run(*, docs_per_iteration, qualities, web="", refined="try again"):
        calls = {"retrieve": 0}

        def fake_retrieve(query, namespace=None, k=None, max_distance=None):
            i = min(calls["retrieve"], len(docs_per_iteration) - 1)
            calls["retrieve"] += 1
            return list(docs_per_iteration[i])

        scores = list(qualities)

        def fake_score(episode, docs):
            quality = scores[min(calls["retrieve"] - 1, len(scores) - 1)]
            return FakeVerdict(quality=quality, refined_query=refined)

        monkeypatch.setattr(rag, "retrieve", fake_retrieve)
        monkeypatch.setattr(rag, "score_relevance", fake_score)
        monkeypatch.setattr(rag, "web_search", lambda q: web)
        monkeypatch.setattr(rag, "deterministic_fix",
                            lambda e: ("client.containers.get(\"x\").restart()",
                                       "OOM pattern detected."))

        outcome = rag.adaptive_retrieve(episode_for(), "oom")
        return outcome, calls

    return run


# ----------------------------------------------------------------------
# The exits that used to lose provenance
# ----------------------------------------------------------------------


def test_the_fallback_exit_keeps_the_ids_of_what_it_retrieved(world):
    """
    The case observed in the real run: documents retrieved, judged poor,
    web empty, decision taken by the ladder -- and provenance recorded
    anyway.
    """
    learned = FakeDoc(id=42, source="verifier")
    outcome, calls = world(
        docs_per_iteration=[[FakeDoc(id=7), learned]],
        qualities=[0.1],            # below the low threshold -> straight to web
        web="",                     # web empty -> ladder
    )

    assert outcome.source == "fallback", "the source still says who decided"
    assert outcome.deterministic_command
    assert outcome.doc_ids == [7, 42], "what the decision was looking at"
    assert outcome.verifier_doc_ids == [42]


def test_the_web_exit_keeps_them_too(world):
    outcome, _ = world(
        docs_per_iteration=[[FakeDoc(id=7), FakeDoc(id=42, source="verifier")]],
        qualities=[0.1],
        web="a web page about restarting containers",
    )

    assert outcome.source == "web"
    assert outcome.doc_ids == [7, 42]
    assert outcome.verifier_doc_ids == [42]


def test_ids_accumulate_across_retries_without_duplicates(world):
    """
    A refined query can return a document the first query already
    returned. That is one document seen twice.
    """
    first = [FakeDoc(id=1), FakeDoc(id=2)]
    second = [FakeDoc(id=2), FakeDoc(id=3, source="verifier")]
    outcome, calls = world(
        docs_per_iteration=[first, second],
        qualities=[0.5, 0.5],       # mid-range twice -> retry, then give up
        web="",
    )

    assert calls["retrieve"] >= 2, "the loop must actually have retried"
    assert outcome.source == "fallback"
    assert outcome.doc_ids == [1, 2, 3], "union, in the order first seen"
    assert outcome.verifier_doc_ids == [3]


def test_a_decision_that_retrieved_nothing_reports_nothing(world):
    outcome, _ = world(docs_per_iteration=[[]], qualities=[0.0], web="")

    assert outcome.source == "fallback"
    assert outcome.doc_ids == []
    assert outcome.verifier_doc_ids == []


# ----------------------------------------------------------------------
# The accepting exit is unchanged
# ----------------------------------------------------------------------


def test_the_accepted_exit_reports_the_documents_it_accepted(world):
    """
    When the judge accepts a retrieval, the provenance is that iteration's
    documents -- not every document seen along the way, because those
    earlier ones are not what the answer was built from.
    """
    first = [FakeDoc(id=1)]
    second = [FakeDoc(id=2, source="verifier")]
    outcome, _ = world(
        docs_per_iteration=[first, second],
        qualities=[0.5, 0.95],      # retry, then accept
    )

    assert outcome.source == "rag_learned", "top hit is a learned document"
    assert outcome.doc_ids == [2]
    assert outcome.verifier_doc_ids == [2]


def test_retrieval_disabled_reports_no_provenance(monkeypatch):
    from app.core.config import settings

    settings.ABLATION_DISABLE_RETRIEVAL = True
    monkeypatch.setattr(rag, "retrieve",
                        lambda *a, **kw: pytest.fail("C1 must not retrieve"))

    outcome = rag.adaptive_retrieve(episode_for(), "oom")

    assert outcome.source == "none"
    assert outcome.doc_ids == []


# ----------------------------------------------------------------------
# And it reaches the record
# ----------------------------------------------------------------------


def test_the_ids_survive_the_trip_to_the_decision_record(world, monkeypatch):
    """
    Provenance that stops at RAGOutcome is provenance nobody can read.
    """
    import app.services.specialists.base as base_mod
    from app.schemas.fix import FixProposal
    from app.schemas.triage import TriageResult

    outcome, _ = world(
        docs_per_iteration=[[FakeDoc(id=7), FakeDoc(id=42, source="verifier")]],
        qualities=[0.1], web="",
    )
    assert outcome.doc_ids == [7, 42]

    monkeypatch.setattr(base_mod, "adaptive_retrieve",
                        lambda episode, namespace: outcome)

    class OomSpecialist(base_mod.SpecialistAgent):
        category = "oom"

    triage = TriageResult(is_error=True, category="oom", severity="high",
                          confidence=0.9, summary="out of memory")
    proposal = OomSpecialist().propose_fix(episode_for(), triage)

    assert isinstance(proposal, FixProposal)
    assert proposal.retrieved_doc_ids == [7, 42]
    assert proposal.retrieved_verifier_doc_ids == [42]
