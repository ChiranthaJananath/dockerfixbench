"""
The single fix-verification check, shared by the live verifier and the
evaluation harness.

The previous check asked one question: did the first 80 characters of the
last raw log line reappear within 30 seconds? A plain restart passes that
whether or not anything was repaired — the log window is empty because
the container just started, not because the fault is gone. Worse, raw
text meant "tick=27" and "tick=28" read as different errors, so a
recurring fault could look resolved on every single tick.

`verify_fix` requires all four of these to hold:

  1. the container is running at every poll across the whole window,
  2. its healthcheck never reports unhealthy, and has left "starting" by
     the end of the window (when it has one),
  3. RestartCount does not rise during the window,
  4. the NORMALISED error signature does not reappear in the post-fix logs.

The window is polled rather than slept through, because a fix that only
looks healthy at the final instant — a restart loop, a delayed crash — is
exactly the failure mode a single end-of-window check cannot see.

This module is the only implementation. `verifier_agent` and the eval
harness both call it, so the harness measures the deployed behaviour
rather than a reimplementation that can drift away from it.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from docker.errors import NotFound

from app.core.config import settings
from app.core.logging import get_logger
from app.schemas.episode import normalize_text

log = get_logger(__name__)


# A normalised log line shorter than this is too generic to treat as a
# signature match: after digits collapse to "#", strings like "retry #"
# would otherwise match almost any signature containing them.
MIN_SIGNATURE_MATCH_CHARS = 12


# ----------------------------------------------------------------------
# Which lines of a signature are evidence that the fault came back
#
# The signature is the episode's last three log lines, and in practice
# some of them are benign: "INFO starting api server" sits right above
# the error that triggered the episode. Matching post-fix logs against
# the WHOLE signature therefore fails a fix precisely when it worked --
# the container restarted, so of course it printed its boot line again.
#
# Only lines that announce a fault count. Everything else is noise the
# fix was never meant to remove.
# ----------------------------------------------------------------------

#: `LogEpisode.signature()` is "exit=<code>|<last log lines>", so the
#: first line arrives with state metadata glued to it. Stripped before
#: anything is matched: "exit=#|" never appears in a container's logs, so
#: leaving it on makes the needle unmatchable.
_SIGNATURE_PREFIX_RE = re.compile(r"^exit=[^|]*\|")

#: A log level that means the line is reporting a fault. Word-bounded, so
#: "errors=0" in a metrics line does not qualify.
_ERROR_LEVEL_RE = re.compile(
    r"\b(error|err|fatal|critical|crit|panic|emerg|alert)\b", re.IGNORECASE)

#: Error phrases this project recognises, shared with the write-back so
#: "what counts as an error line" and "what a learned document may say
#: about it" cannot drift apart. Lives here because `verifier_agent`
#: imports this module, so the dependency only runs one way.
ERROR_KEYWORDS: tuple[str, ...] = (
    # network
    "connection refused",
    "connection reset",
    "no route to host",
    "name or service not known",
    "temporary failure in name resolution",
    "address already in use",
    "port is already allocated",
    # memory
    "out of memory",
    "oomkilled",
    "cannot allocate memory",
    # disk
    "no space left on device",
    "disk quota exceeded",
    # permissions
    "permission denied",
    "operation not permitted",
    "access denied",
    # dependency / config
    "module not found",
    "no such file or directory",
    "command not found",
    "missing environment variable",
    # runtime
    "timed out",
    "timeout",
    "too many open files",
    "segmentation fault",
    "healthcheck failed",
    "unhealthy",
    "authentication failed",
    "database is locked",
)


def is_error_line(line: str) -> bool:
    """
    Does this log line announce a fault?

    True when it carries an error-ish level or one of ERROR_KEYWORDS.
    Deliberately generous about levels and phrasing: a missed error line
    costs a false success, which is the expensive direction, while a
    benign line wrongly treated as an error only makes the check
    stricter.
    """
    text = (line or "").lower()
    if not text.strip():
        return False
    if _ERROR_LEVEL_RE.search(text):
        return True
    return any(keyword in text for keyword in ERROR_KEYWORDS)


def signature_needles(signature: str) -> list[str]:
    """
    The normalised fault-announcing lines of `signature`.

    Accepts either the raw signature or the normalised one. The raw form
    is what callers should pass, because normalisation collapses all
    whitespace and takes the line structure with it -- a normalised
    signature arrives as a single line and is treated as one, which keeps
    the old behaviour for callers that have nothing better to offer.

    When no line announces a fault -- an episode identified only by its
    exit code, say -- the LAST line stands in, because something has to
    represent the error and the final line is the one the episode was
    cut at.
    """
    lines = [_SIGNATURE_PREFIX_RE.sub("", line)
             for line in (signature or "").splitlines() if line.strip()]
    lines = [line for line in lines if line.strip()]
    if not lines:
        return []

    chosen = [line for line in lines if is_error_line(line)] or lines[-1:]

    needles = []
    for line in chosen:
        normalised = normalize_text(line)
        if len(normalised) >= MIN_SIGNATURE_MATCH_CHARS:
            needles.append(normalised)
    return needles


@lru_cache(maxsize=1)
def _client():
    """
    Docker client, built on first use.

    Deliberately lazy: a module-level `docker.from_env()` makes importing
    this module fail wherever the daemon is unreachable, which would take
    the test suite and the harness down with it.
    """
    import docker

    return docker.from_env()


def verify_fix(
    container_name: str,
    signature: str,
    window_s: int,
) -> tuple[bool, str]:
    """
    Observe a container for `window_s` seconds and decide whether the fix
    held. Returns (success, notes).

    The caller invokes this AFTER the fix command has returned, so the
    window never contains the fix's own restart and that restart is not
    counted against it.

    `signature` is the episode's error signature, RAW for preference:
    only its fault-announcing lines are used for the recurrence check,
    and normalisation destroys the line structure needed to tell them
    apart (see `signature_needles`).

    Any inability to observe the container is a failure, not a pass: an
    unverifiable fix must not be written back as knowledge.
    """
    window_s = max(0, int(window_s))
    poll_s = max(1, int(settings.VERIFIER_POLL_SECONDS))
    window_start = datetime.now(timezone.utc)

    try:
        container = _client().containers.get(container_name)
    except NotFound:
        return False, "Container does not exist after the fix."
    except Exception as e:
        return False, f"Could not inspect container: {e}"

    # Baseline taken from the post-fix state, so the restart the fix
    # itself performed is already accounted for.
    baseline_restarts = _restart_count(container)

    deadline = time.monotonic() + window_s
    polls = 0
    health: str | None = None

    while True:
        polls += 1
        try:
            container.reload()
        except NotFound:
            return False, f"Container disappeared {polls} poll(s) into the window."
        except Exception as e:
            return False, f"Could not inspect container at poll {polls}: {e}"

        status = (container.status or "").lower()
        if status != "running":
            return False, (
                f"Container status is {status!r} at poll {polls} of the "
                f"{window_s}s window; it did not stay running."
            )

        health = _health_status(container)
        if health == "unhealthy":
            return False, f"Healthcheck reported unhealthy at poll {polls}."

        restarts = _restart_count(container)
        if (baseline_restarts is not None and restarts is not None
                and restarts > baseline_restarts):
            return False, (
                f"RestartCount rose {baseline_restarts} -> {restarts} during "
                f"the window; the container is restart-looping."
            )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(poll_s, remaining))

    # "starting" is fine mid-window -- a just-restarted container is
    # expected to report it -- but a container that never leaves it has
    # not come back, it is merely not dead yet. Treating that as success
    # is how a half-restarted service gets written back as a working fix.
    if health == "starting":
        return False, (
            f"Healthcheck still 'starting' at the end of the {window_s}s "
            "window; the container never became healthy."
        )

    recurred, where = _signature_recurred(container, signature, window_start)
    if recurred:
        return False, where

    return True, (
        f"Stayed running across {polls} poll(s) over {window_s}s, "
        f"health={health or 'none'}, RestartCount steady at "
        f"{baseline_restarts}, error signature absent."
    )


# ---------------- helpers ----------------


def _restart_count(container) -> int | None:
    """Docker's own restart counter; None when it cannot be read."""
    try:
        value = (container.attrs or {}).get("RestartCount")
        return int(value) if value is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def _health_status(container) -> str | None:
    """
    Healthcheck state, lowercased, or None when the image defines no
    healthcheck. "starting" is tolerated mid-window -- a container that
    has just been restarted is expected to report it -- but verify_fix
    rejects it at the final poll.
    """
    try:
        health = ((container.attrs or {}).get("State") or {}).get("Health") or {}
        status = health.get("Status")
        return status.lower() if status else None
    except AttributeError:
        return None


def post_fix_window_start(moment: datetime) -> datetime:
    """
    The moment to read post-fix logs from, rounded UP to the next second.

    docker-py converts a `since` datetime to an integer Unix timestamp and
    discards the microseconds (`docker.utils.datetime_to_timestamp`), so a
    `since` of 12:00:00.9 is sent as 12:00:00 and the daemon returns
    everything from the start of that second -- up to a second of log the fix
    had not yet run for. A restart does NOT clear a container's log history,
    so those lines are the FAULT, and the check reads them as the fault
    coming back.

    Observed: `unhealthy_hang_002` under C4_calibrated reported "Error
    signature reappeared" while the independent oracle said the container was
    running and healthy. That scenario logs its error every 2 seconds, so
    whether the leaked second contained one was a coin flip -- the same fix
    passed under four other configurations.

    Rounding up costs at most the first second of a 30-second window. The
    asymmetry is the argument: rounding down fails a WORKING fix for a line
    printed before the fix ran, while rounding up can only miss a fault that
    fired once in that first second and never again -- which is not a
    recurrence by this check's own definition.

    The oracle does the same thing in its own code (`_rfc3339` in the
    harness) and must keep doing it there: it may not import from the module
    it judges, so this duplication is deliberate.
    """
    moment = moment.astimezone(timezone.utc)
    if moment.microsecond:
        moment = moment.replace(microsecond=0) + timedelta(seconds=1)
    return moment


def _signature_recurred(
    container,
    signature: str,
    since: datetime,
) -> tuple[bool, str]:
    """
    Did the same ERROR come back during the window?

    The post-fix log is normalised with the same rules that produced the
    signature, then searched for each of the signature's error lines.
    Comparing normalised forms is what makes "tick=27" and "tick=28" the
    same error, which the old raw-substring check could not see; using
    only the error lines is what stops a reappearing "INFO starting api
    server" from failing a fix that worked. The window starts at
    `post_fix_window_start(since)`, which is what stops a line printed
    BEFORE the fix from doing the same.
    """
    needles = signature_needles(signature)
    if not needles:
        return False, ""

    try:
        raw = container.logs(since=post_fix_window_start(since),
                             until=datetime.now(timezone.utc))
        text = raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else str(raw)
    except Exception as e:
        # Fail closed: an unreadable log window is not evidence of success.
        return True, f"Could not read post-fix logs: {e}"

    # Normalised as one block: whitespace collapses either way, so a
    # needle taken from one line still appears as a contiguous substring.
    haystack = normalize_text(text)
    for needle in needles:
        if needle in haystack:
            return True, (
                "Error signature reappeared in the post-fix window: "
                f"{needle[:120]!r}"
            )

    return False, ""
