"""Pydantic schemas for the chat system."""
from pydantic import BaseModel, Field


class SessionCreate(BaseModel):
    title: str | None = None


class SessionResponse(BaseModel):
    id: int
    title: str
    created_at: str


class MessageRequest(BaseModel):
    content: str


class ToolStep(BaseModel):
    tool: str
    args: dict
    result: str


class PendingActionResponse(BaseModel):
    id: int
    tool_name: str
    tool_args: dict
    summary: str
    status: str
    result: str | None = None


class MessageResponse(BaseModel):
    id: int
    role: str                       # user | assistant | tool | confirm
    content: str
    tool_name: str | None = None
    tool_args: dict | None = None
    created_at: str
    # only populated for role == "confirm"
    pending_id: int | None = None
    status: str | None = None       # pending | executed | failed | rejected


class ChatTurnResponse(BaseModel):
    reply: str
    steps: list[ToolStep] = []
    pending: list[PendingActionResponse] = []
    messages: list[MessageResponse] = []


class ResolvePendingRequest(BaseModel):
    """
    Body for POST /chat/pending/{id}.

    `password` is read, compared, and discarded. It is NEVER persisted to the
    database and never echoed back in any response.
    """
    approve: bool
    password: str | None = Field(default=None, repr=False)


class ChatConfigResponse(BaseModel):
    require_password: bool
    confirm_before_run: bool
