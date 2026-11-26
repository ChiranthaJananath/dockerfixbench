"""
Per-container watcher thread.

Responsibilities:
  - Stream logs from one Docker container.
  - Feed lines to an EpisodeBuilder.
  - When an episode is ready, invoke the graph (triage + specialist).
  - Apply the Tier-5 confidence gate:
      * auto-execute high-confidence fixes, OR
      * push to UI for approval.
  - After execution, schedule Tier-7 verification.

There is ONE watcher thread per enabled container, managed by
`watcher_manager.py`.
"""
from __future__ import annotations

from functools import lru_cache

import time
from datetime import datetime, timezone
from threading import Event

import docker
from docker.errors import APIError, NotFound

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.error_log import ErrorLog
from app.services.broadcast.ws_broadcaster import broadcast_threadsafe
from app.services.decision.approval_gate import should_auto_execute
from app.services.execution import action_manager
from app.services.ingestion.episode_builder import EpisodeBuilder
from app.services.orchestrator.graph import build_graph
from app.services.verification.verifier_agent import schedule_verification

log = get_logger(__name__)
@lru_cache(maxsize=1)
def _client():
    """
    Docker client, built on first use.

    Deliberately lazy: a module-level `docker.from_env()` makes IMPORTING
    this module fail wherever the daemon is unreachable, which takes the
    whole application down with it -- the FastAPI app, the test suite and
    the evaluation harness, none of which need a daemon to be imported.
    Observed: with Docker Desktop stopped, `tests/test_api_auth.py` could
    not even be collected.

    Same pattern as allow_list, checks and protection.
    """
    import docker

    return docker.from_env()
_graph = build_graph()

# ----------------------------------------------------------------------
# De-duplication / cooldown
#
# A recurring error (e.g. a connection timeout printed every tick) would
# otherwise spawn a fresh fix proposal on every single tick. We keep the
# epoch time of the last proposal per (container, normalised-signature)
# and suppress re-proposals inside EPISODE_COOLDOWN_SECONDS.
# ----------------------------------------------------------------------
_recent_fixes: dict[tuple[str, str], float] = {}


def _on_cooldown(container_name: str, norm_signature: str) -> bool:
    key = (container_name, norm_signature)
    last = _recent_fixes.get(key, 0.0)
    return (time.time() - last) < settings.EPISODE_COOLDOWN_SECONDS


def _mark_proposed(container_name: str, norm_signature: str) -> None:
    _recent_fixes[(container_name, norm_signature)] = time.time()


def watch_container(container_name: str, stop_event: Event) -> None:
    """Main loop — runs in a daemon thread for one container."""
    builder = EpisodeBuilder(container_name)
    last_since = int(time.time())

    log.info("watcher started: %s", container_name)

    while not stop_event.is_set():
        try:
            container = _client().containers.get(container_name)
            container.reload()

            if container.status != "running":
                log.info("watcher[%s]: container not running (status=%s); waiting",
                         container_name, container.status)
                time.sleep(2)
                continue

            log_stream = container.logs(stream=True, follow=True, since=last_since)

            for raw in log_stream:
                if stop_event.is_set():
                    return

                line = raw.decode("utf-8", errors="ignore").rstrip("\n")
                if not line:
                    continue

                last_since = int(time.time())
                builder.add_line(line)
                broadcast_threadsafe(container_name, {"type": "log", "line": line})

                if builder.should_emit():
                    episode = builder.build(container)
                    _process_episode(episode)

            if not stop_event.is_set():
                log.info("watcher[%s]: log stream ended; reconnecting", container_name)
                time.sleep(1)

        except NotFound:
            log.warning("watcher[%s]: container not found; retrying", container_name)
            broadcast_threadsafe(container_name, {
                "type": "system_error", "message": "container not found"
            })
            time.sleep(3)

        except APIError as e:
            log.warning("watcher[%s]: docker API error: %s", container_name, e)
            time.sleep(2)

        except Exception as e:
            log.exception("watcher[%s] unexpected error: %s", container_name, e)
            time.sleep(2)

    log.info("watcher stopped: %s", container_name)


# ----------------------------------------------------------------------

def _process_episode(episode) -> None:
    """Run one episode through the graph and act on the proposal."""
    try:
        result = _graph.invoke({"episode": episode})
    except Exception as e:
        log.exception("graph invoke failed: %s", e)
        broadcast_threadsafe(episode.container_name, {
            "type": "system_error", "message": f"graph: {e}"
        })
        return

    triage = result.get("triage")
    proposal = result.get("proposal")

    # Always broadcast analysis result so the UI updates
    if triage:
        broadcast_threadsafe(episode.container_name, {
            "type": "analysis",
            "is_error": triage.is_error,
            "category": triage.category,
            "severity": triage.severity,
            "confidence": triage.confidence,
            "summary": triage.summary,
        })

    if not (triage and triage.is_error and proposal):
        return  # healthy episode — nothing to do

    # --- Cooldown / de-duplication ---------------------------------
    # If we already proposed a fix for this same (normalised) error
    # recently, suppress the duplicate instead of spamming the operator.
    norm_sig = episode.normalized_signature()
    if _on_cooldown(episode.container_name, norm_sig):
        log.info("watcher[%s]: error suppressed (cooldown active)",
                 episode.container_name)
        broadcast_threadsafe(episode.container_name, {
            "type": "suppressed",
            "reason": "cooldown",
            "message": "Same error already handled recently — skipping duplicate fix.",
            "category": triage.category,
        })
        return
    _mark_proposed(episode.container_name, norm_sig)

    broadcast_threadsafe(episode.container_name, {
        "type": "fix_suggestion",
        "command": proposal.command,
        "confidence": proposal.confidence,
        "source": proposal.source,
        "reason": proposal.reason,
        "rag_quality": proposal.rag_quality_score,
        "rag_iterations": proposal.rag_iterations,
    })

    # Persist audit record
    _persist_error_log(episode, triage, proposal)

    # Create a pending action
    action = action_manager.create(
        container_name=episode.container_name,
        category=triage.category,
        command=proposal.command,
        confidence=proposal.confidence,
        source=proposal.source,
        reason=proposal.reason,
        error_signature=episode.signature(),
        normalized_signature=norm_sig,
    )

    # Tier 5: gate
    if should_auto_execute(proposal.confidence, proposal.command):
        updated = action_manager.approve_and_execute(action.action_id)
        broadcast_threadsafe(episode.container_name, {
            "type": "action_result",
            "action_id": updated.action_id,
            "status": updated.status,
            "message": updated.result_message,
            "command": updated.command,
            "confidence": updated.confidence,
            "source": updated.source,
            "reason": updated.reason,
        })

        # Tier 7: schedule verification ONLY for actually-executed fixes
        if updated.status == "executed" and not updated.verification_scheduled:
            updated.verification_scheduled = True
            # Reached only after approve_and_execute() returned, so the
            # verification window starts after the fix command finished
            # and does not contain the restart the fix performed.
            schedule_verification(
                container_name=episode.container_name,
                category=triage.category,
                error_signature=action.error_signature,
                normalized_signature=norm_sig,
                executed_command=updated.command,
                confidence=updated.confidence,
            )
    else:
        broadcast_threadsafe(episode.container_name, {
            "type": "approval_required",
            "action_id": action.action_id,
            "command": action.command,
            "confidence": action.confidence,
            "source": action.source,
            "reason": action.reason,
            "threshold": settings.APPROVAL_MIN_CONFIDENCE,
        })


def _persist_error_log(episode, triage, proposal) -> None:
    db = SessionLocal()
    try:
        db.add(ErrorLog(
            container_name=episode.container_name,
            category=triage.category,
            raw_episode=episode.as_prompt_text(),
            suggested_command=proposal.command,
            confidence=proposal.confidence,
            source=proposal.source,
        ))
        db.commit()
    except Exception as e:
        log.warning("error_log persist failed: %s", e)
        db.rollback()
    finally:
        db.close()
