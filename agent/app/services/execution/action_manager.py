"""
In-memory pending-action store.

Each suggested fix is wrapped in a `PendingAction` and assigned a UUID.
The UI uses that UUID to approve/deny via the /actions/{id} endpoint.

This is in-memory because actions are short-lived (resolved in seconds).
For multi-replica deployments, swap this for Redis without changing callers.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from app.core.logging import get_logger
from app.services.execution.allow_list import execute as execute_allowed

log = get_logger(__name__)


@dataclass
class PendingAction:
    action_id: str
    container_name: str
    category: str
    command: str
    confidence: float
    source: str
    reason: str
    status: str  # pending | approved | denied | executed | failed
    created_at: str
    error_signature: str
    # Raw signature above is what the operator saw, and is what the
    # FixOutcome audit row records. The normalised form below is what the
    # verifier matches on and what keys the write-back success count, so
    # both travel with the action.
    normalized_signature: str = ""
    result_message: str = ""
    verification_scheduled: bool = False
    extras: dict = field(default_factory=dict)


_STORE: dict[str, PendingAction] = {}


def create(
    *,
    container_name: str,
    category: str,
    command: str,
    confidence: float,
    source: str,
    reason: str,
    error_signature: str,
    normalized_signature: str = "",
) -> PendingAction:
    aid = str(uuid4())
    action = PendingAction(
        action_id=aid,
        container_name=container_name,
        category=category,
        command=command,
        confidence=confidence,
        source=source,
        reason=reason,
        status="pending",
        created_at=datetime.now(timezone.utc).isoformat(),
        error_signature=error_signature,
        normalized_signature=normalized_signature,
    )
    _STORE[aid] = action
    return action


def get(action_id: str) -> Optional[PendingAction]:
    return _STORE.get(action_id)


def list_pending() -> list[dict]:
    return [asdict(a) for a in _STORE.values() if a.status == "pending"]


def deny(action_id: str) -> Optional[PendingAction]:
    action = _STORE.get(action_id)
    if not action:
        return None
    if action.status in _TERMINAL:
        return action
    action.status = "denied"
    action.result_message = "Denied by operator."
    return action


#: Statuses that mean the action has already been decided on. Re-deciding
#: one of these is a no-op — this is what prevents the "5x action executed"
#: bug when an operator clicks the approve button multiple times.
_TERMINAL = {"approved", "executed", "denied", "failed"}


def approve_and_execute(action_id: str) -> Optional[PendingAction]:
    action = _STORE.get(action_id)
    if not action:
        return None

    # Idempotency guard: only a still-pending action may be executed.
    if action.status in _TERMINAL:
        log.info("approve_and_execute: action %s already %s — ignoring",
                 action_id, action.status)
        return action

    action.status = "approved"
    try:
        msg = execute_allowed(action.command, action.container_name)
        action.status = "executed"
        action.result_message = msg
    except Exception as e:
        action.status = "failed"
        action.result_message = str(e)
        log.exception("execution failed for action %s", action_id)
    return action
