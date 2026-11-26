"""Persistent audit trail of every error + suggested fix."""
from sqlalchemy import Column, Integer, String, Text, Float, DateTime, func
from app.models.base import Base


class ErrorLog(Base):
    __tablename__ = "error_logs"

    id = Column(Integer, primary_key=True, index=True)
    container_name = Column(String, index=True, nullable=False)
    category = Column(String, index=True, nullable=False)
    raw_episode = Column(Text, nullable=False)
    suggested_command = Column(Text, nullable=False)
    confidence = Column(Float, nullable=False)
    source = Column(String, nullable=False)  # rag | web | fallback
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
