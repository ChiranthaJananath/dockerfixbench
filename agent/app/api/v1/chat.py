"""
Chat API.

  GET    /chat/config                        what the UI needs to render approvals
  POST   /chat/sessions                      create a session
  GET    /chat/sessions                      list sessions (newest first)
  DELETE /chat/sessions/{id}                 delete a session + its messages
  GET    /chat/sessions/{id}/messages        full message history
  POST   /chat/sessions/{id}/messages        send a message -> runs the agent
  GET    /chat/sessions/{id}/pending         open (unresolved) proposals
  POST   /chat/sessions/{id}/pending/cancel  cancel every open proposal
  POST   /chat/pending/{id}                  approve or reject one proposal
  POST   /chat/_redact_secrets               scrub passwords from existing history

SECURITY NOTE
-------------
The execution password arrives ONLY in the body of POST /chat/pending/{id}.
It is compared with `hmac.compare_digest` and then dropped. It is never
written to chat_messages, never written to chat_pending_actions, never sent
to the LLM, and never included in a response body.

CONCURRENCY NOTE
----------------
While a session has an unresolved proposal, further chat messages do NOT run
the agent. Without this guard, saying "approve" in the chat box makes the LLM
propose the same action again, and again, forever — one pending row per turn.
"""
from __future__ import annotations

import hmac
import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.logging import get_logger
from app.models.chat import ChatMessage, ChatPendingAction, ChatSession
from app.schemas.chat import (
    ChatConfigResponse,
    ChatTurnResponse,
    MessageRequest,
    MessageResponse,
    PendingActionResponse,
    ResolvePendingRequest,
    SessionCreate,
    SessionResponse,
    ToolStep,
)
from app.services.chat.agent import (
    execute_tool,
    run_turn,
    suggest_title,
    summarise_after_execution,
)

log = get_logger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])

MASK = "••••••"

WAITING_NOTE = (
    "There's still an action waiting for your decision. Use the "
    "**Approve & Run** or **Reject** button on the card above — typing here "
    "won't run it.\n\n"
    "Please don't type the execution password into the chat box; it goes in "
    "the masked field on the card itself."
)


# ---------------------------------------------------------------------------
# secret handling
# ---------------------------------------------------------------------------

def _configured_password() -> str:
    return str(getattr(settings, "CHAT_ACTION_PASSWORD", "") or "")


def _password_required() -> bool:
    return bool(getattr(settings, "CHAT_REQUIRE_PASSWORD", True)) and bool(_configured_password())


def _password_ok(supplied: str | None) -> bool:
    """Constant-time comparison so the check can't be timed."""
    if not _password_required():
        return True
    return hmac.compare_digest(str(supplied or ""), _configured_password())


def redact(text: str) -> str:
    """Mask the execution password anywhere it appears in free text."""
    pw = _configured_password()
    if not pw or not text:
        return text
    return text.replace(pw, MASK)


# ---------------------------------------------------------------------------
# DTO helpers
# ---------------------------------------------------------------------------

def _session_dto(s: ChatSession) -> SessionResponse:
    return SessionResponse(id=s.id, title=s.title, created_at=s.created_at.isoformat())


def _parse_args(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _pending_dto(pa: ChatPendingAction) -> PendingActionResponse:
    return PendingActionResponse(
        id=pa.id,
        tool_name=pa.tool_name,
        tool_args=_parse_args(pa.tool_args) or {},
        summary=pa.summary,
        status=pa.status,
        result=pa.result,
    )


def _message_dto(m: ChatMessage,
                 pending_by_msg: dict[int, ChatPendingAction] | None = None) -> MessageResponse:
    pending_id = None
    status = None
    if m.role == "confirm":
        pa = (pending_by_msg or {}).get(m.id)
        if pa is not None:
            pending_id = pa.id
            status = pa.status
        else:
            # orphaned confirm message (pending row deleted) — show it inert
            status = "rejected"

    return MessageResponse(
        id=m.id,
        role=m.role,
        content=redact(m.content or ""),
        tool_name=m.tool_name,
        tool_args=_parse_args(m.tool_args),
        created_at=m.created_at.isoformat(),
        pending_id=pending_id,
        status=status,
    )


def _thread(db: Session, session_id: int) -> list[MessageResponse]:
    rows = db.query(ChatMessage).filter(ChatMessage.session_id == session_id)\
        .order_by(ChatMessage.id).all()
    pendings = db.query(ChatPendingAction)\
        .filter(ChatPendingAction.session_id == session_id).all()
    by_msg = {p.message_id: p for p in pendings if p.message_id is not None}
    return [_message_dto(m, by_msg) for m in rows]


def _open_pending(db: Session, session_id: int) -> list[ChatPendingAction]:
    return db.query(ChatPendingAction).filter(
        ChatPendingAction.session_id == session_id,
        ChatPendingAction.status == "pending",
    ).order_by(ChatPendingAction.id).all()


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------

@router.get("/config", response_model=ChatConfigResponse)
def chat_config():
    """Tells the UI whether to show a password field on approval cards."""
    return ChatConfigResponse(
        require_password=_password_required(),
        confirm_before_run=True,
    )


# ---------------------------------------------------------------------------
# sessions
# ---------------------------------------------------------------------------

@router.post("/sessions", response_model=SessionResponse, status_code=201)
def create_session(payload: SessionCreate, db: Session = Depends(get_db)):
    s = ChatSession(title=payload.title or "New chat")
    db.add(s)
    db.commit()
    db.refresh(s)
    return _session_dto(s)


@router.get("/sessions", response_model=list[SessionResponse])
def list_sessions(db: Session = Depends(get_db)):
    rows = db.query(ChatSession).order_by(ChatSession.id.desc()).all()
    return [_session_dto(s) for s in rows]


@router.delete("/sessions/{session_id}")
def delete_session(session_id: int, db: Session = Depends(get_db)):
    s = db.get(ChatSession, session_id)
    if not s:
        raise HTTPException(404, "Session not found")
    db.delete(s)
    db.commit()
    return {"message": "deleted"}


@router.get("/sessions/{session_id}/messages", response_model=list[MessageResponse])
def get_messages(session_id: int, db: Session = Depends(get_db)):
    s = db.get(ChatSession, session_id)
    if not s:
        raise HTTPException(404, "Session not found")
    return _thread(db, session_id)


# ---------------------------------------------------------------------------
# pending inspection / escape hatch
# ---------------------------------------------------------------------------

@router.get("/sessions/{session_id}/pending", response_model=list[PendingActionResponse])
def list_pending(session_id: int, db: Session = Depends(get_db)):
    """Open proposals for this session. Useful for debugging a stuck card."""
    return [_pending_dto(p) for p in _open_pending(db, session_id)]


@router.post("/sessions/{session_id}/pending/cancel", response_model=ChatTurnResponse)
def cancel_all_pending(session_id: int, db: Session = Depends(get_db)):
    """
    Cancel every unresolved proposal in a session.

    Escape hatch for a session that got stuck (e.g. duplicate proposals piled
    up before the guard existed). Nothing is executed.
    """
    rows = _open_pending(db, session_id)
    for pa in rows:
        pa.status = "rejected"
        pa.result = "Cancelled in bulk by the user."
        pa.resolved_at = datetime.now(timezone.utc)
    if rows:
        db.add(ChatMessage(
            session_id=session_id, role="assistant",
            content=f"Cleared {len(rows)} pending action(s). Nothing was run.",
        ))
    db.commit()
    return ChatTurnResponse(
        reply=f"Cancelled {len(rows)} pending action(s).",
        steps=[], pending=[], messages=_thread(db, session_id),
    )


# ---------------------------------------------------------------------------
# send a message
# ---------------------------------------------------------------------------

@router.post("/sessions/{session_id}/messages", response_model=ChatTurnResponse)
def send_message(session_id: int, payload: MessageRequest, db: Session = Depends(get_db)):
    s = db.get(ChatSession, session_id)
    if not s:
        raise HTTPException(404, "Session not found")

    raw_text = payload.content.strip()
    if not raw_text:
        raise HTTPException(400, "Empty message")

    # Mask any password pasted into the chat box before it is stored or shown.
    user_text = redact(raw_text)

    if not db.query(ChatMessage).filter(ChatMessage.session_id == session_id).first():
        s.title = suggest_title(user_text)

    db.add(ChatMessage(session_id=session_id, role="user", content=user_text))
    db.commit()

    # ---- GUARD: don't run the agent while something awaits approval --------
    # Otherwise "approve" / "ok" / anything else makes the model re-propose
    # the same action and we pile up duplicate pending rows forever.
    open_pending = _open_pending(db, session_id)
    if open_pending:
        db.add(ChatMessage(session_id=session_id, role="assistant", content=WAITING_NOTE))
        db.commit()
        return ChatTurnResponse(
            reply=WAITING_NOTE,
            steps=[],
            pending=[_pending_dto(p) for p in open_pending],
            messages=_thread(db, session_id),
        )

    # replay only user/assistant text turns for context
    prior = db.query(ChatMessage).filter(
        ChatMessage.session_id == session_id,
        ChatMessage.role.in_(["user", "assistant"]),
    ).order_by(ChatMessage.id).all()
    history = [{"role": m.role, "content": redact(m.content)} for m in prior[:-1]]

    result = run_turn(user_text, history)

    # read-only tool steps that already ran
    for step in result.steps:
        db.add(ChatMessage(
            session_id=session_id, role="tool", content=step.result,
            tool_name=step.tool, tool_args=json.dumps(step.args),
        ))

    db.add(ChatMessage(session_id=session_id, role="assistant", content=result.reply))
    db.commit()

    # proposals awaiting approval -> one "confirm" message + one pending row each
    pending_dtos: list[PendingActionResponse] = []
    for prop in result.pending:
        confirm_msg = ChatMessage(
            session_id=session_id,
            role="confirm",
            content=prop.summary,
            tool_name=prop.tool,
            tool_args=json.dumps(prop.args),
        )
        db.add(confirm_msg)
        db.commit()
        db.refresh(confirm_msg)

        pa = ChatPendingAction(
            session_id=session_id,
            message_id=confirm_msg.id,
            tool_name=prop.tool,
            tool_args=json.dumps(prop.args),
            summary=prop.summary,
            status="pending",
        )
        db.add(pa)
        db.commit()
        db.refresh(pa)
        pending_dtos.append(_pending_dto(pa))

    return ChatTurnResponse(
        reply=result.reply,
        steps=[ToolStep(tool=x.tool, args=x.args, result=x.result) for x in result.steps],
        pending=pending_dtos,
        messages=_thread(db, session_id),
    )


# ---------------------------------------------------------------------------
# approve / reject a pending action
# ---------------------------------------------------------------------------

@router.post("/pending/{pending_id}", response_model=ChatTurnResponse)
def resolve_pending(pending_id: int, payload: ResolvePendingRequest,
                    db: Session = Depends(get_db)):
    pa = db.get(ChatPendingAction, pending_id)
    if not pa:
        raise HTTPException(404, "Pending action not found")

    if pa.status != "pending":
        # already decided — idempotent, just return the thread
        return ChatTurnResponse(
            reply="", steps=[], pending=[], messages=_thread(db, pa.session_id),
        )

    session_id = pa.session_id
    args = _parse_args(pa.tool_args) or {}

    # ---------- reject ----------
    if not payload.approve:
        pa.status = "rejected"
        pa.result = "Cancelled by the user."
        pa.resolved_at = datetime.now(timezone.utc)
        db.add(ChatMessage(
            session_id=session_id, role="assistant",
            content=f"Cancelled — I did not run `{pa.tool_name}`.",
        ))
        db.commit()
        return ChatTurnResponse(
            reply="Cancelled.", steps=[], pending=[], messages=_thread(db, session_id),
        )

    # ---------- approve: verify the password, then forget it ----------
    if not _password_ok(payload.password):
        # Nothing is written to the transcript on a bad password, so failed
        # attempts leave no trace in the chat history.
        log.warning("rejected approval for pending action %s: bad password", pending_id)
        raise HTTPException(403, "Incorrect execution password.")

    result_text = execute_tool(pa.tool_name, args)
    ok = not result_text.lower().startswith(
        ("failed", "tool '", "unknown tool", "could not", "image ", "container '")
    )

    pa.status = "executed" if ok else "failed"
    pa.result = result_text
    pa.resolved_at = datetime.now(timezone.utc)

    db.add(ChatMessage(
        session_id=session_id, role="tool", content=result_text,
        tool_name=pa.tool_name, tool_args=pa.tool_args,
    ))
    db.add(ChatMessage(
        session_id=session_id, role="assistant",
        content=summarise_after_execution(pa.tool_name, args, result_text),
    ))
    db.commit()

    return ChatTurnResponse(
        reply=result_text,
        steps=[ToolStep(tool=pa.tool_name, args=args, result=result_text)],
        pending=[],
        messages=_thread(db, session_id),
    )


# ---------------------------------------------------------------------------
# one-off cleanup for history written under the old flow
# ---------------------------------------------------------------------------

@router.post("/_redact_secrets")
def redact_secrets(db: Session = Depends(get_db)):
    """Permanently scrub the execution password out of stored chat messages."""
    pw = _configured_password()
    if not pw:
        return {"message": "No password configured; nothing to redact.", "updated": 0}

    rows = db.query(ChatMessage).filter(ChatMessage.content.contains(pw)).all()
    for m in rows:
        m.content = m.content.replace(pw, MASK)
    db.commit()
    return {"message": f"Redacted {len(rows)} message(s).", "updated": len(rows)}
