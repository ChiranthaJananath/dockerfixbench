"""
TIER 2 — Triage Agent.

Cheapest model in the pipeline. Runs locally via Ollama. Decides:
  (a) is this episode actually showing an error?
  (b) which category (network/oom/disk/dependency/config/application)?
  (c) severity?

The output drives downstream routing. Healthy episodes terminate here.
"""
from __future__ import annotations

import json
import re

from app.core.config import settings
from app.core.logging import get_logger
from app.llm import failures
from app.llm.factory import get_triage_llm
from app.prompts.triage import TRIAGE_PROMPT
from app.schemas.episode import LogEpisode
from app.schemas.triage import TriageResult

log = get_logger(__name__)


def triage(episode: LogEpisode) -> TriageResult:
    """Classify an episode. Always returns a `TriageResult` (never raises)."""
    # Ablation C0: no LLM anywhere. The client is not even constructed, so
    # a missing API key cannot turn this arm into a disguised LLM run.
    if not settings.USE_LLM:
        result = _keyword_fallback(
            episode, summary="USE_LLM=False — deterministic keyword triage.",
        )
    else:
        llm = get_triage_llm()
        prompt = TRIAGE_PROMPT.format(episode_text=episode.as_prompt_text())

        try:
            resp = llm.invoke(prompt)
            failures.observe(failures.TRIAGE, resp)
            raw = getattr(resp, "content", "") or ""
            data = _safe_json(raw)

            # Empty or unparseable is a failure, not "is_error=False". The
            # defaults below would otherwise turn a truncated reply into a
            # confident verdict that nothing is wrong.
            reason = failures.unusable_reason(raw, data, "is_error")
            if reason:
                failures.record(failures.TRIAGE, reason, raw)
                result = _keyword_fallback(episode)
            else:
                result = TriageResult(
                    is_error=bool(data.get("is_error", False)),
                    category=data.get("category", "unknown"),
                    severity=data.get("severity", "low"),
                    confidence=float(data.get("confidence", 0.5)),
                    summary=str(data.get("summary", "")),
                )
        except Exception as e:
            failures.record(failures.TRIAGE, f"{type(e).__name__}", str(e))
            result = _keyword_fallback(episode)

    # Keyword safety net: if any line clearly says "error" but the LLM said no,
    # override. Same pattern as the older project, kept for robustness.
    if _has_strong_error_signal(episode) and not result.is_error:
        result = result.model_copy(update={
            "is_error": True,
            "category": _guess_category(episode),
            "confidence": max(result.confidence, 0.65),
            "summary": result.summary or "Keyword override.",
        })

    log.info("triage[%s] is_error=%s category=%s sev=%s conf=%.2f",
             episode.container_name, result.is_error, result.category,
             result.severity, result.confidence)
    return result


# ---------- helpers ----------

def _safe_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return {}


def _has_strong_error_signal(episode: LogEpisode) -> bool:
    if episode.state.status == "exited" and (episode.state.exit_code or 0) != 0:
        return True
    blob = " ".join(episode.lines[-10:]).lower()
    return any(kw in blob for kw in ("error", "exception", "fatal", "panic", "oomkilled"))


def _guess_category(episode: LogEpisode):
    blob = " ".join(episode.lines[-10:]).lower()
    if "oomkilled" in blob or episode.state.exit_code == 137:
        return "oom"
    if "no space left" in blob:
        return "disk"
    if "refused" in blob or "timeout" in blob or "unreachable" in blob:
        return "network"
    if "missing" in blob and "env" in blob:
        return "config"
    if "traceback" in blob or "exception" in blob:
        return "application"
    return "unknown"


def _keyword_fallback(
    episode: LogEpisode,
    summary: str = "LLM unavailable — keyword fallback used.",
) -> TriageResult:
    """
    Keyword-only classification.

    Reached either when the LLM call fails, or deliberately when
    USE_LLM=False — hence the overridable summary, so a record shows
    which of the two happened.
    """
    is_err = _has_strong_error_signal(episode)
    return TriageResult(
        is_error=is_err,
        category=_guess_category(episode) if is_err else "unknown",
        severity="medium" if is_err else "low",
        confidence=0.55,
        summary=summary,
    )
