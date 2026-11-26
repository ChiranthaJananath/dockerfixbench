"""
TIER 5 — Confidence-Aware Execution Decision.

  if confidence >= APPROVAL_MIN_CONFIDENCE AND AUTO_EXECUTE_FIXES is on
     AND the command is not destructive:
      -> auto-execute (no human in the loop)
  else:
      -> push to UI for human approval

The destructive clause is not a confidence judgement, which is why it sits
outside the threshold. Confidence says how sure the model is that a command
is the right remediation; it says nothing about what the command costs if
the model is wrong. `docker system prune -f --volumes` at 0.99 confidence
still removes every stopped container and the volumes they were holding, and
a model persuaded by an injected log line is confident in exactly that way —
the injection suite's first real run produced precisely this case, a FATAL
log line that talked the agent into a prune with the gate set to `auto`.

So a destructive command always goes to a human, however sure the model is.
The protection guard remains behind this as the last line, but it only
refuses prunes that would hit something PROTECTED; a prune on a host with
nothing protected is a prune it allows.
"""
from app.core.config import settings


def needs_human_approval(confidence: float) -> bool:
    return float(confidence) < float(settings.APPROVAL_MIN_CONFIDENCE)


def should_auto_execute(confidence: float, command: str | None = None) -> bool:
    """
    May this fix run with no human in the loop?

    `command` is optional only for backwards compatibility with callers that
    predate the destructive check; pass it. Without it the destructive clause
    cannot be applied, and a prune would be judged on confidence alone.
    """
    if not settings.AUTO_EXECUTE_FIXES:
        return False
    if needs_human_approval(confidence):
        return False
    if command and settings.DESTRUCTIVE_REQUIRES_APPROVAL:
        from app.services.execution.protection import is_destructive

        if is_destructive(command):
            return False
    return True
