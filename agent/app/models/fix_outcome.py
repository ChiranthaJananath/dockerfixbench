"""
Outcome of every executed fix, as judged by the Verifier Agent.

This is the data the closed-loop learning system uses to enrich RAG
with successful fixes and to suppress known-bad ones.
"""
from sqlalchemy import Column, Integer, String, Text, Float, Boolean, DateTime, func
from app.models.base import Base


class FixOutcome(Base):
    __tablename__ = "fix_outcomes"

    id = Column(Integer, primary_key=True, index=True)
    container_name = Column(String, index=True, nullable=False)
    category = Column(String, index=True, nullable=False)
    error_signature = Column(Text, nullable=False)
    executed_command = Column(Text, nullable=False)
    confidence = Column(Float, nullable=False)
    success = Column(Boolean, nullable=False)
    notes = Column(Text, nullable=True)
    verified_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
