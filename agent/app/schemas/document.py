from pydantic import BaseModel


class DocumentResponse(BaseModel):
    id: int
    namespace: str
    document_meta: str | None
    message: str
