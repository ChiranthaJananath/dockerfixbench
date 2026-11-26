"""
FastAPI entry point.

Startup sequence:
  1. configure logging
  2. ensure the pgvector extension + every table exists
  3. build the HNSW vector index (idempotent)
  4. capture the running asyncio loop so background threads can broadcast
  5. start watcher threads for every enabled container
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Index, text

from app.api.v1.router import router as v1_router
from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.core.logging import configure_logging, get_logger
from app.core.security import assert_auth_configured
from app.models import Base, Document
from app.services.broadcast.ws_broadcaster import set_main_loop
from app.services.orchestrator import watcher_manager

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging("INFO")

    # 0. Refuse to serve dangerous endpoints unauthenticated. Checked
    #    before the database and the watchers, so a misconfigured server
    #    fails immediately instead of after it has started acting.
    assert_auth_configured()

    # 1. Postgres pgvector extension + tables
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=engine)

    # 2. HNSW vector index — idempotent
    Index(
        "vector_documents_embedding_idx",
        Document.embedding,
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    ).create(bind=engine, checkfirst=True)

    # 3. give background threads access to this event loop for WS broadcast
    set_main_loop(asyncio.get_running_loop())

    # 4. start watchers
    db = SessionLocal()
    try:
        log.info("starting watchers for enabled containers")
        watcher_manager.start_enabled(db)
    finally:
        db.close()

    yield  # ---- application runs ----

    log.info("shutting down")


app = FastAPI(
    title="Docker Error Fixer v2",
    version="0.2.0",
    description=(
        "Autonomous Docker error resolver — windowed multi-modal ingestion, "
        "specialist multi-agent dispatch, adaptive RAG, "
        "verifier-driven closed-loop learning."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# v1 routes
app.include_router(v1_router, prefix="/api/v1")


# ---------- static frontend ----------
BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/config")
def get_config():
    return JSONResponse({"apiBaseUrl": settings.API_BASE_URL})


@app.get("/", response_class=HTMLResponse)
async def root():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    inject = (
        "<script>window.__APP_CONFIG__ = "
        f'{{ apiBaseUrl: {("null" if not settings.API_BASE_URL else repr(settings.API_BASE_URL))} }};'
        "</script>"
    )
    return HTMLResponse(
        html.replace("</head>", inject + "\n</head>") if "</head>" in html else inject + html
    )
