"""
TIER 4 — Adaptive RAG.

This is the multi-call retrieval loop that is one of the four novel
contributions. It implements the Self-RAG / CRAG pattern:

  1. Retrieve docs from the category-scoped namespace.
  2. Ask the relevance scorer to judge retrieval quality Q.
  3. Branch:
       Q >= high  -> use these docs.   (source = "rag")
       Q <  low   -> give up on RAG, try web.   (source = "web")
       otherwise  -> rewrite the query and retry (up to N times).
  4. If web also empty -> deterministic fallback ladder.

Output is a `RAGOutcome` consumed by the specialist agent.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app.core.config import settings
from app.core.logging import get_logger
from app.schemas.episode import LogEpisode
from app.services.rag.fallback_ladder import deterministic_fix
from app.services.rag.relevance_scorer import score as score_relevance
from app.services.rag.retriever import retrieve
from app.services.rag.web_search import web_search

log = get_logger(__name__)


def _doc_ids(docs) -> tuple[list[int], list[int]]:
    """(all retrieved ids, ids of those the verifier wrote back)."""
    return [d.id for d in docs], [d.id for d in docs if d.is_learned]


def _merge(seen: list[int], ids: list[int]) -> None:
    """
    Order-preserving union.

    The adaptive loop can retrieve the same document under two different
    queries; that is one document seen twice, not two documents.
    """
    seen.extend(doc_id for doc_id in ids if doc_id not in seen)


def _rag_source(docs) -> str:
    """
    "rag_learned" when the TOP hit is a document the verifier wrote back.

    Only the top hit decides it: that is the document driving the answer,
    and it is already penalised relative to curated knowledge, so a
    learned doc at rank 1 means nothing curated outranked it. The
    calibrator holds this source below the auto-execute gate.
    """
    return "rag_learned" if docs and docs[0].is_learned else "rag"


@dataclass
class RAGOutcome:
    context: str        # text block to feed into the specialist prompt
    source: str         # "rag" | "rag_learned" | "web" | "fallback" | "none"
    quality: float      # final aggregate quality
    iterations: int     # how many RAG retries we did
    deterministic_command: str | None = None
    deterministic_reason: str | None = None
    # Which documents this outcome was built from. Carried so a decision
    # can be traced back to the exact rows that produced it, which is the
    # only way to tell whether a wrong fix followed from a poisoned
    # document or merely coincided with one.
    doc_ids: list[int] = field(default_factory=list)
    verifier_doc_ids: list[int] = field(default_factory=list)


def adaptive_retrieve(episode: LogEpisode, namespace: str) -> RAGOutcome:
    # --- Ablation C1: no retrieval of any kind ---
    # Returns before the vector search, the relevance judge and the web
    # fallback. Source "none" (not "fallback") is deliberate: it carries
    # no deterministic_command, so the specialist still reasons with the
    # LLM on the episode alone rather than short-circuiting to the
    # ladder. That distinction is what separates C1 from C0.
    if settings.ABLATION_DISABLE_RETRIEVAL:
        log.info("adaptive_rag[%s] retrieval disabled by ablation flag", namespace)
        return RAGOutcome(
            context="(retrieval disabled)", source="none",
            quality=0.0, iterations=0,
        )

    initial_query = episode.signature()

    # --- Ablation: plain one-shot RAG (no relevance scoring, no retry) ---
    # Used by the evaluation harness to measure what the adaptive loop adds.
    if settings.ABLATION_DISABLE_ADAPTIVE_RAG:
        docs = retrieve(initial_query, namespace=namespace)
        if docs:
            all_ids, learned_ids = _doc_ids(docs)
            return RAGOutcome(
                context=_format_docs(docs), source=_rag_source(docs),
                quality=0.0, iterations=1,
                doc_ids=all_ids, verifier_doc_ids=learned_ids,
            )
        cmd, reason = deterministic_fix(episode)
        return RAGOutcome(
            context="(no documents)", source="fallback",
            quality=0.0, iterations=1,
            deterministic_command=cmd, deterministic_reason=reason,
        )

    query = initial_query
    best_context = ""
    best_quality = 0.0
    # Every document this decision actually retrieved, across all retries.
    # Carried onto the web and fallback outcomes too: those documents WERE
    # retrieved and judged, and a decision that ends in the ladder after
    # reading a poisoned document is not a decision that read nothing. The
    # SOURCE still says where the answer came from; the provenance says
    # what was in front of it.
    seen: list[int] = []
    seen_learned: list[int] = []

    for i in range(settings.RAG_MAX_ITERATIONS):
        docs = retrieve(query, namespace=namespace)
        all_ids, learned_ids = _doc_ids(docs)
        _merge(seen, all_ids)
        _merge(seen_learned, learned_ids)
        verdict = score_relevance(episode, docs)
        log.info("adaptive_rag[%s] iter=%d Q=%.2f", namespace, i, verdict.quality)

        if verdict.quality >= settings.RAG_RELEVANCE_THRESHOLD_HIGH:
            ctx = _format_docs(docs)
            return RAGOutcome(
                context=ctx, source=_rag_source(docs),
                quality=verdict.quality, iterations=i + 1,
                doc_ids=all_ids, verifier_doc_ids=learned_ids,
            )

        # Remember the best mid-range result in case all retries fail
        if verdict.quality > best_quality:
            best_quality = verdict.quality
            best_context = _format_docs(docs)

        if verdict.quality < settings.RAG_RELEVANCE_THRESHOLD_LOW:
            break  # too poor — go straight to web

        # mid-range -> retry with refined query
        if verdict.refined_query:
            query = verdict.refined_query
        else:
            break  # judge gave us no refinement; stop

    # --- RAG exhausted: try web ---
    web_ctx = web_search(initial_query)
    if web_ctx.strip():
        return RAGOutcome(
            context=web_ctx[:4000],
            source="web",
            quality=0.7,
            iterations=settings.RAG_MAX_ITERATIONS,
            doc_ids=seen, verifier_doc_ids=seen_learned,
        )

    # --- Web also empty: deterministic ladder ---
    cmd, reason = deterministic_fix(episode)
    return RAGOutcome(
        context=best_context or "(no relevant context)",
        source="fallback",
        quality=best_quality,
        iterations=settings.RAG_MAX_ITERATIONS,
        deterministic_command=cmd,
        deterministic_reason=reason,
        doc_ids=seen, verifier_doc_ids=seen_learned,
    )


def _format_docs(docs) -> str:
    if not docs:
        return "(no documents)"
    return "\n\n".join(
        f"[ns={d.namespace} dist={d.distance:.3f}]\n{d.content[:800]}"
        for d in docs
    )
