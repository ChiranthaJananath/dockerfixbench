"""
TIER 3 — Specialist Agent base class.

Every specialist shares the same scaffold:
  1. Run Adaptive RAG (Tier 4) with its own namespace.
  2. Render the SPECIALIST_PROMPT, passing in category-specific guidance.
  3. Parse the JSON fix proposal.
  4. Calibrate confidence using source-aware floors/ceilings.

Subclasses only need to set:
  - category
  - namespace
  - category_guidance text
"""
from __future__ import annotations

import json
import re
from abc import ABC
from typing import ClassVar

from app.core.config import settings
from app.core.logging import get_logger
from app.llm import failures
from app.llm.factory import get_main_llm
from app.prompts.specialist import SPECIALIST_PROMPT
from app.schemas.episode import LogEpisode
from app.schemas.fix import FixProposal
from app.schemas.triage import TriageResult
from app.services.decision.confidence_calibrator import calibrate
from app.services.rag.adaptive_rag import RAGOutcome, adaptive_retrieve
from app.services.rag.fallback_ladder import deterministic_fix

log = get_logger(__name__)


class SpecialistAgent(ABC):
    category: ClassVar[str] = "unknown"
    namespace: ClassVar[str] = "general"
    category_guidance: ClassVar[str] = ""

    def propose_fix(self, episode: LogEpisode, triage: TriageResult) -> FixProposal:
        # Ablation C0: no LLM and no retrieval. The deterministic ladder
        # alone, which is the floor every LLM configuration must beat.
        if not settings.USE_LLM:
            rag = RAGOutcome(
                context="(LLM disabled)", source="fallback",
                quality=0.0, iterations=0,
            )
            cmd, reason = deterministic_fix(episode)
            raw_conf = 0.55
            source = "fallback"
        else:
            # Step 1: Adaptive RAG
            rag = adaptive_retrieve(episode, namespace=self.namespace)

            # Shortcut: deterministic fallback already chose a command —
            # we don't need the LLM at all. Guarded on source == "fallback"
            # so the retrieval-disabled arm (source "none") does NOT take
            # it: C1 must still exercise the LLM, on the episode alone.
            if rag.source == "fallback" and rag.deterministic_command:
                cmd = rag.deterministic_command
                reason = rag.deterministic_reason or "Deterministic fallback."
                raw_conf = 0.55
                source = "fallback"
            else:
                # Step 2: ask the LLM to compose the final fix
                cmd, raw_conf, source, reason = self._invoke_llm(episode, triage, rag)

        # Step 3: calibrate confidence
        calibrated = calibrate(raw_conf, source, triage.confidence)

        proposal = FixProposal(
            command=cmd,
            confidence=calibrated,
            source=source,
            reason=reason,
            requires_approval=False,  # gate decides this later
            rag_quality_score=rag.quality,
            rag_iterations=rag.iterations,
            retrieved_doc_ids=list(rag.doc_ids),
            retrieved_verifier_doc_ids=list(rag.verifier_doc_ids),
        )
        log.info("specialist[%s] cmd=%s conf=%.2f source=%s",
                 self.category, cmd[:60], calibrated, source)
        return proposal

    # ---------- internals ----------

    def _invoke_llm(self, episode: LogEpisode, triage: TriageResult, rag):
        prompt = SPECIALIST_PROMPT.format(
            category=self.category,
            category_guidance=self.category_guidance,
            container_name=episode.container_name,
            triage_summary=triage.summary,
            triage_conf=triage.confidence,
            episode_text=episode.as_prompt_text(),
            # "rag_learned" is still retrieval: its context must reach the
            # prompt, or the learned document would lower the confidence
            # band without supplying the evidence that earned it.
            rag_context=(rag.context if rag.source in ("rag", "rag_learned")
                         else "(rag returned nothing)"),
            web_context=rag.context if rag.source == "web" else "(web fallback not used)",
        )

        try:
            resp = get_main_llm().invoke(prompt)
            failures.observe(failures.SPECIALIST, resp)
            raw = getattr(resp, "content", "") or ""
            data = _safe_json(raw)
            why = failures.unusable_reason(raw, data, "command")
            if why:
                failures.record(failures.SPECIALIST, why, raw)
                data = {}
        except Exception as e:
            failures.record(failures.SPECIALIST, f"{type(e).__name__}", str(e))
            data = {}

        cmd = (data.get("command") or "").strip()
        if not cmd:
            # No usable command: fall back to the deterministic ladder. The
            # failure above has already been counted, so a run can tell this
            # apart from the ladder being chosen on its merits.
            from app.services.rag.fallback_ladder import deterministic_fix
            cmd, reason = deterministic_fix(episode)
            return cmd, 0.55, "fallback", reason

        return (
            cmd,
            float(data.get("confidence", 0.6)),
            rag.source,          # ← was: (data.get("source") or rag.source).lower()
            (data.get("reason") or "Auto-repair recommendation.").strip(),
        )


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
