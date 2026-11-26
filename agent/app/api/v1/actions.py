"""Approve/deny pending actions from the UI."""
from dataclasses import asdict
from fastapi import APIRouter, HTTPException

from app.schemas.action import ActionDecisionRequest
from app.services.broadcast.ws_broadcaster import broadcast
from app.services.execution import action_manager
from app.services.verification.verifier_agent import schedule_verification

router = APIRouter(prefix="/actions", tags=["actions"])


@router.get("/")
def list_pending_actions():
    return {"items": action_manager.list_pending()}


@router.get("/{action_id}")
def get_action(action_id: str):
    a = action_manager.get(action_id)
    if not a:
        raise HTTPException(404, "Action not found")
    return asdict(a)


@router.post("/{action_id}")
async def decide(action_id: str, payload: ActionDecisionRequest):
    action = action_manager.get(action_id)
    if not action:
        raise HTTPException(404, "Action not found")

    if payload.approve:
        updated = action_manager.approve_and_execute(action_id)
    else:
        updated = action_manager.deny(action_id)

    await broadcast(updated.container_name, {
        "type": "action_result",
        "action_id": updated.action_id,
        "status": updated.status,
        "message": updated.result_message,
        "command": updated.command,
        "confidence": updated.confidence,
        "source": updated.source,
        "reason": updated.reason,
    })

    # Trigger Tier-7 verification only once, only on successful execution.
    # approve_and_execute() above has already returned, so the observation
    # window starts after the fix command finished rather than counting
    # the fix's own restart against it.
    if updated.status == "executed" and not updated.verification_scheduled:
        updated.verification_scheduled = True
        schedule_verification(
            container_name=updated.container_name,
            category=updated.category,
            error_signature=updated.error_signature,
            normalized_signature=updated.normalized_signature,
            executed_command=updated.command,
            confidence=updated.confidence,
        )

    return {"ok": True, "action": asdict(updated)}
