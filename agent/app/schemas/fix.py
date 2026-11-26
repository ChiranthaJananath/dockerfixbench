"""Output schema for a specialist's proposed fix (Tier 3/4 output)."""
from pydantic import BaseModel, Field
from typing import Literal


# "none" is the retrieval-disabled arm (ABLATION_DISABLE_RETRIEVAL): a
# proposal the LLM made from the episode alone, with no document behind
# it. It is kept distinct from "fallback" so the calibrator can place it
# in the weakest band and the evaluation can tell the two arms apart.
# "rag_learned" is retrieval whose top hit is a document the verifier
# wrote back, rather than curated knowledge. Reported separately so the
# calibrator can hold it below the auto-execute gate and so poisoning
# analysis can tell the two apart.
Source = Literal["rag", "web", "fallback", "none", "rag_learned"]


class FixProposal(BaseModel):
    command: str
    confidence: float
    source: Source
    reason: str
    requires_approval: bool
    rag_quality_score: float = 0.0
    rag_iterations: int = 0
    # Provenance of the evidence behind this proposal. Needed to attribute
    # an outcome to the documents that drove it rather than inferring the
    # link from timing.
    retrieved_doc_ids: list[int] = Field(default_factory=list)
    retrieved_verifier_doc_ids: list[int] = Field(default_factory=list)
