from pydantic import BaseModel


class ActionDecisionRequest(BaseModel):
    approve: bool


class ActionResponse(BaseModel):
    action_id: str
    container_name: str
    category: str
    command: str
    confidence: float
    source: str
    reason: str
    status: str
    result_message: str
    created_at: str
