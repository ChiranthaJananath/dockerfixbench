"""
Chat system persistence.

  chat_sessions         one row per conversation
  chat_messages         every message: user / assistant / tool / confirm
  chat_pending_actions  tool calls awaiting the user's Approve / Reject  <-- NEW

IMPORTANT: `chat_pending_actions` is a NEW table, so `Base.metadata.create_all()`
creates it automatically on the next startup. No migration is needed and no
existing table is altered.
"""
from sqlalchemy import (
    Column, Integer, String, Text, DateTime, ForeignKey, func,
)
from sqlalchemy.orm import relationship

from app.models.base import Base


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String, nullable=False, default="New chat")
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    messages = relationship(
        "ChatMessage",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ChatMessage.id",
    )
    pending_actions = relationship(
        "ChatPendingAction",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="ChatPendingAction.id",
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("chat_sessions.id", ondelete="CASCADE"),
                        index=True, nullable=False)
    # user | assistant | tool | confirm
    role = Column(String, nullable=False)
    content = Column(Text, nullable=False, default="")
    # set for role == "tool" and role == "confirm"
    tool_name = Column(String, nullable=True)
    tool_args = Column(Text, nullable=True)         # JSON string
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)

    session = relationship("ChatSession", back_populates="messages")


class ChatPendingAction(Base):
    """
    A tool call the assistant wants to run, held until the user approves.

    NOTHING sensitive is stored here — the execution password is verified
    in-memory during the approve request and is never written to any table.
    """
    __tablename__ = "chat_pending_actions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("chat_sessions.id", ondelete="CASCADE"),
                        index=True, nullable=False)
    # links back to the role="confirm" message so the card can be updated
    message_id = Column(Integer, nullable=True, index=True)

    tool_name = Column(String, nullable=False)
    tool_args = Column(Text, nullable=False, default="{}")   # JSON string
    summary = Column(Text, nullable=False, default="")       # human-readable

    # pending | executed | failed | rejected
    status = Column(String, nullable=False, default="pending", index=True)
    result = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    resolved_at = Column(DateTime(timezone=True), nullable=True)

    session = relationship("ChatSession", back_populates="pending_actions")
