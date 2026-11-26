"""
Vector store entries used by the Adaptive RAG retriever.

Each row has:
  - `namespace`: which specialist this doc belongs to
    (network | oom | disk | dependency | config | application | general)
  - `content`: the human-readable fix knowledge
  - `embedding`: 384-d MiniLM-L6 vector
  - `source`: where the entry came from ("manual" | "verifier")
"""
from sqlalchemy import Column, Integer, String, Text, DateTime, func
from pgvector.sqlalchemy import Vector

from app.models.base import Base


class Document(Base):
    __tablename__ = "vector_documents"

    id = Column(Integer, primary_key=True, index=True)
    namespace = Column(String, index=True, nullable=False, default="general")
    document_meta = Column(String, nullable=True)
    content = Column(Text, nullable=False)
    embedding = Column(Vector(384), nullable=False)
    source = Column(String, nullable=False, default="manual")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
