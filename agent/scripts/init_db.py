"""
Standalone DB bootstrap.

Run with:
    uv run python -m scripts.init_db

Creates the pgvector extension, all tables, and the HNSW index.
"""
from sqlalchemy import Index, text

from app.core.database import engine
from app.models import Base, Document


def main() -> None:
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        print("✓ pgvector extension ready")

    Base.metadata.create_all(bind=engine)
    print("✓ tables created")

    Index(
        "vector_documents_embedding_idx",
        Document.embedding,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    ).create(bind=engine, checkfirst=True)
    print("✓ HNSW vector index ready")

    print("\nDatabase ready. You can now start the app:")
    print("    uv run uvicorn app.main:app --reload")


if __name__ == "__main__":
    main()
