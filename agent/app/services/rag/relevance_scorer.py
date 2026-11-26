"""
TIER 4 (sub-step) — Relevance Scorer.

CRAG-style: ask an LLM to judge whether the retrieved documents actually
help fix THIS specific error. Returns:
  - per-document labels ("relevant" / "partial" / "irrelevant"),
  - aggregate quality Q in [0,1],
  - a refined query to retry with if Q is mid-range.

This is the part that turns "blind retrieval" into "retrieval-aware
reasoning" — one of the novel research contributions.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import List

from app.core.config import settings
from app.core.logging import get_logger
from app.llm import failures
from app.llm.factory import get_judge_llm
from app.prompts.relevance import RELEVANCE_PROMPT
from app.schemas.episode import LogEpisode
from app.services.rag.retriever import RetrievedDoc

log = get_logger(__name__)


@dataclass
class RelevanceVerdict:
    per_doc: List[str]       # ["relevant", "partial", "irrelevant", ...]
    quality: float           # aggregate in [0,1]
    refined_query: str       # may be empty


def score(episode: LogEpisode, docs: List[RetrievedDoc]) -> RelevanceVerdict:
    if not docs:
        return RelevanceVerdict(per_doc=[], quality=0.0, refined_query="")

    # Ablation C0: no LLM anywhere. The distance heuristic also returns an
    # empty refined_query, which stops the adaptive loop from issuing an
    # LLM-authored query rewrite.
    if not settings.USE_LLM:
        verdict = _distance_fallback(docs)
        log.info("relevance: USE_LLM=False — distance heuristic Q=%.2f docs=%d",
                 verdict.quality, len(docs))
        return verdict

    docs_text = "\n\n".join(
        f"[doc {i+1}] (ns={d.namespace}, dist={d.distance:.3f})\n{d.content[:600]}"
        for i, d in enumerate(docs)
    )

    prompt = RELEVANCE_PROMPT.format(
        episode_text=episode.as_prompt_text(),
        documents=docs_text,
    )

    try:
        resp = get_judge_llm().invoke(prompt)
        failures.observe(failures.JUDGE, resp)
        raw = getattr(resp, "content", "") or ""
        data = _safe_json(raw)

        # An unusable reply is a FAILURE, not a verdict of zero. `_safe_json`
        # returns {} for an empty or unparseable reply, and
        # `{}.get("aggregate_quality", 0.0)` is 0.0 -- indistinguishable from
        # the judge having read the documents and found them irrelevant. That
        # verdict sends the adaptive loop to the web and then to the ladder,
        # so a truncated reply used to make the adaptive configuration look
        # worse with nothing in the log to say why.
        reason = failures.unusable_reason(raw, data, "aggregate_quality")
        if reason:
            failures.record(failures.JUDGE, reason, raw)
            verdict = _distance_fallback(docs)
        else:
            quality = max(0.0, min(1.0, float(data.get("aggregate_quality", 0.0))))
            verdict = RelevanceVerdict(
                per_doc=data.get("per_doc") or [],
                quality=quality,
                refined_query=str(data.get("refined_query", "")),
            )
    except Exception as e:
        failures.record(failures.JUDGE, f"{type(e).__name__}", str(e))
        verdict = _distance_fallback(docs)

    log.info("relevance: Q=%.2f docs=%d refined=%r",
             verdict.quality, len(docs), bool(verdict.refined_query))
    return verdict


# ---------- helpers ----------

def _safe_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return {}


def _distance_fallback(docs: List[RetrievedDoc]) -> RelevanceVerdict:
    """If the judge LLM fails, infer quality from cosine distance."""
    if not docs:
        return RelevanceVerdict([], 0.0, "")
    best = docs[0].distance
    # distance 0 -> Q=1, distance 1 -> Q=0
    q = max(0.0, min(1.0, 1.0 - best))
    return RelevanceVerdict(per_doc=["unknown"] * len(docs), quality=q, refined_query="")
