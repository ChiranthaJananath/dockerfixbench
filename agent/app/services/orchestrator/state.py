"""
LangGraph state object — shared across all graph nodes.
"""
from typing import Optional, TypedDict

from app.schemas.episode import LogEpisode
from app.schemas.fix import FixProposal
from app.schemas.triage import TriageResult


class PipelineState(TypedDict, total=False):
    # Input
    episode: LogEpisode

    # Triage output
    triage: Optional[TriageResult]

    # Specialist output
    proposal: Optional[FixProposal]
