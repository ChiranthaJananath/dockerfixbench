"""
Document ingestion for the RAG corpus.

Accepts .pdf and .docx and stores the text in vector_documents with the
specified namespace (network | oom | disk | dependency | config | application | general).
"""
import io
import fitz  # PyMuPDF
import docx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.document import Document
from app.schemas.document import DocumentResponse
from app.services.rag.embedder import embed

router = APIRouter(prefix="/documents", tags=["documents"])


VALID_NAMESPACES = {
    "general", "network", "oom", "disk", "dependency", "config", "application",
}


@router.post("/", response_model=DocumentResponse, status_code=201)
async def add_document(
    namespace: str = Form("general"),
    document_meta: str = Form(None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    if namespace not in VALID_NAMESPACES:
        raise HTTPException(400, f"Invalid namespace. Use one of {sorted(VALID_NAMESPACES)}")

    data = await file.read()
    name = (file.filename or "").lower()
    if name.endswith(".pdf"):
        text = _from_pdf(data)
    elif name.endswith(".docx"):
        text = _from_docx(data)
    else:
        raise HTTPException(400, "Only .pdf and .docx are supported.")

    text = text.strip()
    if not text:
        raise HTTPException(400, "No readable text extracted.")

    vec = embed(text)
    row = Document(
        namespace=namespace,
        document_meta=document_meta,
        content=text,
        embedding=vec,
        source="manual",
    )
    db.add(row)
    db.commit()
    db.refresh(row)

    return DocumentResponse(
        id=row.id,
        namespace=row.namespace,
        document_meta=row.document_meta,
        message=f"Document added to namespace '{namespace}'.",
    )


def _from_pdf(b: bytes) -> str:
    text = []
    with fitz.open(stream=b, filetype="pdf") as doc:
        for p in doc:
            text.append(p.get_text("text"))
    return "\n".join(text)


def _from_docx(b: bytes) -> str:
    d = docx.Document(io.BytesIO(b))
    return "\n".join(p.text for p in d.paragraphs)
