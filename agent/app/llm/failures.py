"""
LLM reply health, counted per episode.

WHY THIS EXISTS
---------------
All three LLM call sites parsed their reply with a `_safe_json` that returns
`{}` on anything it cannot read. An empty reply therefore produced an empty
dict, and an empty dict produced a *plausible* answer from the defaults:

  * the relevance judge got `aggregate_quality` 0.0 — "nothing retrieved is
    relevant" — which is a real verdict with real consequences. It sends the
    adaptive loop to the web and then to the deterministic ladder, so the one
    configuration whose whole point is the judge (C3_adaptive_rag) scores
    worse because of a parse failure that nothing reported.
  * triage got `is_error=False, category="unknown"`,
  * the specialist got no command and fell through to the ladder.

None of it raised, so none of it was logged, and the ablation would have
attributed the loss to the component instead of to the bug.

The trigger was a token budget: the judge was built with `max_tokens=256`
while a reasoning model spends tokens on thinking before it emits anything.
Run out mid-thought and the content comes back empty. That is fixed in the
factory, but a budget is a guess and the next model will have a different
appetite — so the failure is now COUNTED rather than relied upon not to
happen.

A failure here is not an error to be swallowed. It is a missing observation,
and a run that cannot tell a judged 0.0 from an unparsed one cannot report
what the judge contributes.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from app.core.logging import get_logger

log = get_logger(__name__)

#: The three call sites, named so a counter cannot be attributed to the wrong
#: one.
JUDGE = "judge"
TRIAGE = "triage"
SPECIALIST = "specialist"
CALL_SITES = (JUDGE, TRIAGE, SPECIALIST)


@dataclass
class LLMFailureCounts:
    """What the LLM replies looked like since the last reset, per call site."""

    #: Replies that could not be used at all.
    judge: int = 0
    triage: int = 0
    specialist: int = 0

    #: Replies the provider cut off (`finish_reason == "length"`). Counted
    #: separately from the above, and in ADDITION to it: a truncated reply
    #: can still parse, and a budget that is quietly clipping every answer
    #: short is worth seeing even when the JSON survived.
    judge_truncated: int = 0
    triage_truncated: int = 0
    specialist_truncated: int = 0

    #: The largest output-token count seen per call site. The evidence for
    #: whether MAX_TOKENS is generous or about to bite.
    max_output_tokens: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return self.judge + self.triage + self.specialist

    @property
    def total_truncated(self) -> int:
        return (self.judge_truncated + self.triage_truncated
                + self.specialist_truncated)

    def as_dict(self) -> dict[str, int]:
        return {"judge": self.judge, "triage": self.triage,
                "specialist": self.specialist}

    def truncations(self) -> dict[str, int]:
        return {"judge": self.judge_truncated, "triage": self.triage_truncated,
                "specialist": self.specialist_truncated}


#: Process-wide, reset per episode by the caller that owns the episode (the
#: harness, or the watcher). A thread-local would be more correct under
#: concurrency; the harness runs one episode at a time and the watcher threads
#: handle one container each, so the simple thing is honest here -- and the
#: counts are reported per episode, which makes a cross-thread leak visible
#: rather than silent.
_counts = LLMFailureCounts()


def reset() -> None:
    """Start counting again. Called once per episode."""
    global _counts
    _counts = LLMFailureCounts()


def snapshot() -> LLMFailureCounts:
    """A copy of the counts so far, safe to store on a record."""
    return replace(_counts, max_output_tokens=dict(_counts.max_output_tokens))


def record(call_site: str, reason: str, detail: str = "") -> None:
    """
    Count one unusable reply and say so in the log.

    Always logged at WARNING: this is the event that silently degraded a
    configuration, so it must be visible without anyone having asked for
    debug output.
    """
    if call_site not in CALL_SITES:
        raise ValueError(f"unknown call site {call_site!r}")

    setattr(_counts, call_site, getattr(_counts, call_site) + 1)
    log.warning("%s LLM reply unusable (%s)%s — using the fallback",
                call_site, reason, f": {detail[:200]}" if detail else "")


def output_tokens(resp) -> int | None:
    """
    Output tokens for one reply, however the provider spells it.

    None when the provider did not say -- which is a missing observation, not
    a zero, so it is never counted as one.
    """
    usage = (getattr(resp, "usage_metadata", None)
             or (getattr(resp, "response_metadata", {}) or {}).get("token_usage")
             or {})
    value = usage.get("output_tokens", usage.get("completion_tokens"))
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def finish_reason(resp) -> str | None:
    """Why the provider stopped generating."""
    meta = getattr(resp, "response_metadata", {}) or {}
    reason = meta.get("finish_reason") or meta.get("stop_reason")
    return str(reason) if reason else None


def observe(call_site: str, resp) -> None:
    """
    Record what this reply cost and whether it was cut off.

    Called for every reply, usable or not. Truncation is counted on its own
    because it is the cause rather than the symptom: a reply cut off at the
    budget may still parse, and a run where every answer is being clipped
    short should say so even when nothing failed outright. An empty reply
    from a reasoning model that spent the whole budget thinking shows up
    here as a truncation AND above as a failure, which is exactly the shape
    of the bug this module was written for.
    """
    if call_site not in CALL_SITES:
        raise ValueError(f"unknown call site {call_site!r}")

    tokens = output_tokens(resp)
    if tokens is not None:
        seen = _counts.max_output_tokens.get(call_site, 0)
        _counts.max_output_tokens[call_site] = max(seen, tokens)

    if finish_reason(resp) == "length":
        attribute = f"{call_site}_truncated"
        setattr(_counts, attribute, getattr(_counts, attribute) + 1)
        from app.core.config import settings

        log.warning("%s LLM reply TRUNCATED at the token budget "
                    "(output=%s, MAX_TOKENS=%s) — raise MAX_TOKENS; a reply "
                    "cut off mid-thought comes back empty",
                    call_site, tokens, settings.MAX_TOKENS)


def unusable_reason(raw: str | None, data: dict | None,
                    required: str | None = None) -> str | None:
    """
    Why this reply cannot be used, or None when it can.

    Three distinct failures, kept distinct because they have different causes:
    an empty reply usually means the token budget ran out mid-thought,
    unparseable JSON means the model ignored the output format, and a missing
    field means it answered a different question. Collapsing them into "the
    default value" is what hid all three.
    """
    if not (raw or "").strip():
        return "empty reply"
    if not data:
        return "unparseable JSON"
    if required and required not in data:
        return f"no {required!r} field"
    return None
