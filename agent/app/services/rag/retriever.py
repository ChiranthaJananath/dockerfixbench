"""
Vector retriever — pgvector cosine-similarity search.

Supports per-specialist `namespace` filtering, which is what gives each
specialist its own knowledge silo.

Documents the verifier wrote back are penalised before ordering. The
system's own conclusions are weaker evidence than curated knowledge: one
false success would otherwise install itself at the top of every later
retrieval for the same error and keep recommending itself. The penalty is
applied inside the SQL expression that both orders and filters, so a
document can never be ranked by one distance and cut off by another.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List

from sqlalchemy import Float, case, cast, select

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.document import Document
from app.services.rag.embedder import embed

log = get_logger(__name__)

#: `source` value written by the verifier agent's closed-loop write-back.
VERIFIER_SOURCE = "verifier"


@dataclass
class RetrievedDoc:
    id: int
    content: str
    meta: str | None
    namespace: str
    distance: float      # EFFECTIVE distance: what ordering and cutoffs use
    source: str = "manual"
    raw_distance: float | None = None  # unpenalised cosine distance, for logs

    @property
    def is_learned(self) -> bool:
        """True for a document the system wrote back to itself."""
        return self.source == VERIFIER_SOURCE

    @property
    def penalty(self) -> float:
        """How much this document was marked down, for logging."""
        if self.raw_distance is None:
            return 0.0
        return round(self.distance - self.raw_distance, 6)


def effective_distance(raw_distance: float, source: str) -> float:
    """
    Python mirror of the SQL ranking expression.

    Exists so the penalty rule can be asserted directly, and so callers
    that rank documents they already hold use the same rule the database
    used. `_distance_expressions` below must stay in step with it.
    """
    if source == VERIFIER_SOURCE:
        return float(raw_distance) + float(settings.VERIFIER_DOC_PENALTY)
    return float(raw_distance)


def _distance_expressions(vector):
    """
    (raw, effective) SQL expressions for one query vector.

    Returned as a pair so the caller uses ONE effective expression for
    both ORDER BY and the max-distance filter. Building them separately
    is how ordering and filtering drift apart.
    """
    raw = Document.embedding.cosine_distance(vector)
    effective = raw + case(
        (Document.source == VERIFIER_SOURCE,
         cast(settings.VERIFIER_DOC_PENALTY, Float)),
        else_=cast(0.0, Float),
    )
    return raw, effective


def retrieve(
    query: str,
    namespace: str | None = None,
    k: int | None = None,
    max_distance: float | None = None,
) -> List[RetrievedDoc]:
    """
    Retrieve the `k` most similar documents to `query`.

    If `namespace` is given, restricts the search to that specialist's silo
    plus the shared "general" namespace. This is the core mechanism that
    isolates Network knowledge from OOM knowledge etc.

    `max_distance`, when given, is compared against the EFFECTIVE distance
    — the same value used for ordering — so a penalised verifier document
    is filtered on the number it was ranked by.
    """
    k = k or settings.RAG_TOP_K
    vector = embed(query)

    db = SessionLocal()
    try:
        raw_expr, effective_expr = _distance_expressions(vector)

        stmt = select(
            Document,
            raw_expr.label("raw_distance"),
            effective_expr.label("distance"),
        )
        if namespace:
            stmt = stmt.where(Document.namespace.in_([namespace, "general"]))
        if max_distance is not None:
            stmt = stmt.where(effective_expr <= max_distance)

        stmt = stmt.order_by(effective_expr).limit(k)
        rows = db.execute(stmt).all()

        docs = [
            RetrievedDoc(
                id=row[0].id,
                content=row[0].content,
                meta=row[0].document_meta,
                namespace=row[0].namespace,
                distance=float(row[2]),
                source=row[0].source,
                raw_distance=float(row[1]),
            )
            for row in rows
        ]
    finally:
        db.close()

    learned = [d for d in docs if d.is_learned]
    if learned:
        log.info(
            "retrieve[%s]: %d/%d hits are self-learned; penalised %+.2f "
            "(raw %s -> effective %s)",
            namespace, len(learned), len(docs), settings.VERIFIER_DOC_PENALTY,
            [round(d.raw_distance, 3) for d in learned],
            [round(d.distance, 3) for d in learned],
        )

    return docs
