"""Output schema for the Triage Agent (Tier 2)."""
from pydantic import BaseModel
from typing import Literal


Category = Literal[
    "network",
    "oom",
    "disk",
    "dependency",
    "config",
    "application",
    "unknown",
]


class TriageResult(BaseModel):
    is_error: bool
    category: Category
    severity: Literal["low", "medium", "high", "critical"]
    confidence: float
    summary: str
