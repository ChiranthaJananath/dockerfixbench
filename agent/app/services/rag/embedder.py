"""
Sentence-Transformers embedder used by the RAG pipeline.

Loaded once on first use, then cached.
"""
from functools import lru_cache
from typing import List

from sentence_transformers import SentenceTransformer

from app.core.config import settings


@lru_cache(maxsize=1)
def _model() -> SentenceTransformer:
    return SentenceTransformer(settings.EMBEDDING_MODEL)


def embed(text: str) -> List[float]:
    return _model().encode([text])[0].tolist()


def embed_batch(texts: list[str]) -> list[list[float]]:
    return [v.tolist() for v in _model().encode(texts)]
