"""
Source-aware confidence calibration.

Bounds the model's raw confidence into a source-specific range, then
blends with the triage agent's confidence. This is the explicit defense
against the "LLM said 0.99 on weak evidence" failure mode.

  RAG exact-match:   0.85 .. 0.98
  Web validation :   0.60 .. 0.80
  RAG self-learned:  0.60 .. 0.80
  Fallback ladder:   0.40 .. 0.69

Final = 0.8 * source_bounded + 0.2 * triage_conf.

CEILINGS BELOW THE GATE
-----------------------
Only curated retrieval may reach the auto-execute gate on its own.
Because the blend adds 0.2 * triage_conf on top of the bounded value, a
band ceiling is NOT the final confidence: triage confidence 1.0 lifts a
0.84 ceiling to 0.8 * 0.84 + 0.2 * 1.0 = 0.872, which clears the 0.85
gate. Any band that must stay under the gate therefore needs a ceiling
of 0.80 or lower, giving 0.84 at worst.

That applies to web-sourced and self-learned evidence alike. A web
snippet is unvetted third-party text reached only after retrieval
already failed, and a learned document is the system's own earlier
conclusion; neither is a basis for acting on a host without a human.
"""
from __future__ import annotations

from app.core.config import settings


# Ceilings at 0.80 keep 0.8 * hi + 0.2 * 1.0 at 0.84, below the 0.85
# gate. Curated retrieval is the only source permitted to open it.
_BOUNDS = {
    "rag":         (0.85, 0.98),
    # Unvetted third-party text, reached only once retrieval has already
    # failed. Was (0.70, 0.84), which produced 0.872 at triage
    # confidence 1.0 and let a web snippet auto-execute.
    "web":         (0.60, 0.80),
    # Retrieval whose top hit is the system's own write-back.
    "rag_learned": (0.60, 0.80),
    "fallback":    (0.40, 0.69),
}


def calibrate(raw_conf: float, source: str, triage_conf: float) -> float:
    # --- Ablation: skip calibration, return raw confidence ---
    # Used by the evaluation harness to measure calibration error (ECE).
    if settings.ABLATION_DISABLE_CALIBRATION:
        return round(max(0.0, min(1.0, float(raw_conf))), 2)

    source = source.lower()
    # Unknown sources are treated as the weakest band. This is what makes
    # the retrieval-disabled arm's source "none" fall into the fallback
    # band without needing its own entry: a proposal made with no evidence
    # must never be scored above one made from a retrieved document.
    if source not in _BOUNDS:
        source = "fallback"

    lo, hi = _BOUNDS[source]
    bounded = max(lo, min(hi, raw_conf if raw_conf > 0 else (lo + hi) / 2))
    final = 0.8 * bounded + 0.2 * float(triage_conf)
    return round(max(0.0, min(1.0, final)), 2)
