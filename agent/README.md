# Docker Error Fixer v2

An autonomous Docker error-resolution system implementing a **7-tier multi-agent architecture** with:

1. Multi-modal log ingestion (logs + metrics + container state)
2. Windowed log *episodes* instead of single-line analysis
3. Lightweight local LLM for triage classification
4. Category-specialist multi-agent dispatch
5. **Adaptive RAG** (CRAG-style) with relevance-aware multi-call retrieval
6. Source-aware confidence calibration
7. Confidence-gated human-in-the-loop approval
8. Allow-listed safe executor
9. **Verifier-driven closed-loop learning** — successful fixes are written back to RAG

This is v2 of the research project — a clean re-implementation of the
[Autonomous-Docker-Error-Fixer](https://github.com/sajeewa0825/Autonomous-Docker-Error-Fixer)
proof of concept.

---

## Architecture overview

```
                Docker logs + metrics + inspect
                              │
                              ▼
  TIER 1  ┌────────────────────────────────────────┐
          │   Sliding-Window Episode Builder ★      │   (logs + state)
          │   LogEpisode{ lines, metrics, state }   │
          └────────────────────────────────────────┘
                              │
                              ▼
  TIER 2  ┌────────────────────────────────────────┐
          │   Triage Agent (local Ollama)           │   binary error +
          │   category + severity + confidence      │   classification
          └────────────────────────────────────────┘
                              │
                          is error?
                       no/  │  \yes
                          END   ▼
  TIER 3  ┌────────────────────────────────────────┐
          │   Specialist Router → Specialist Agent  │ ★ category-isolated
          │   (network | oom | disk | dep | cfg |   │   RAG namespaces
          │    application)                         │
          └────────────────────────────────────────┘
                              │
                              ▼
  TIER 4  ┌────────────────────────────────────────┐
          │   Adaptive RAG (Self-RAG / CRAG)        │ ★ relevance-aware
          │   retrieve → judge Q → rewrite/retry    │   multi-call
          │   or fall through to web → fallback     │
          └────────────────────────────────────────┘
                              │
                              ▼
  TIER 5  ┌────────────────────────────────────────┐
          │   Confidence Gate (calibrated conf)     │
          │   conf >= τ → auto · else → human       │
          └────────────────────────────────────────┘
                              │
                              ▼
  TIER 6  ┌────────────────────────────────────────┐
          │   Allow-Listed Executor (safety wall)   │
          │   ~6 command patterns only              │
          └────────────────────────────────────────┘
                              │
                              ▼
  TIER 7  ┌────────────────────────────────────────┐
          │   Verifier Agent ★ closed-loop          │
          │   wait N s · did error stop?            │
          │     yes → write fix back into RAG       │
          │     no  → record negative, escalate     │
          └────────────────────────────────────────┘
```

★ = research-novel components.

---

## Folder structure

```
docker-error-fixer-v2/
├── pyproject.toml              # UV-managed dependencies (Python 3.11+)
├── docker-compose.yml          # Postgres+pgvector + app
├── Dockerfile
├── .env.example                # Every knob, documented
├── README.md                   # ← you are here
│
├── scripts/
│   └── init_db.py              # standalone DB bootstrap
│
├── evaluation/                 # << evaluation harness (see evaluation/README.md)
│   ├── scenarios.py            # labelled synthetic error dataset
│   ├── metrics.py              # detection / classification / ECE / ...
│   ├── simulate.py             # offline run through the real pipeline
│   ├── ablation.py             # per-component ablation study
│   ├── error_injector.py       # Docker-based end-to-end injection
│   └── run.py                  # CLI: uv run python -m evaluation.run
│
└── app/
    ├── main.py                 # FastAPI entry point
    │
    ├── core/                   # cross-cutting plumbing
    │   ├── config.py           # pydantic-settings
    │   ├── database.py         # SQLAlchemy engine + session
    │   └── logging.py          # structured logging
    │
    ├── models/                 # SQLAlchemy ORM (one Base, one file per table)
    │   ├── base.py
    │   ├── container.py
    │   ├── document.py         # RAG corpus (pgvector 384-d)
    │   ├── error_log.py        # audit trail
    │   └── fix_outcome.py      # verifier results (closed loop)
    │
    ├── schemas/                # pydantic DTOs
    │   ├── container.py
    │   ├── document.py
    │   ├── action.py
    │   ├── episode.py          # LogEpisode (Tier 1 output)
    │   ├── triage.py           # TriageResult (Tier 2 output)
    │   └── fix.py              # FixProposal (Tier 3/4 output)
    │
    ├── llm/
    │   └── factory.py          # one place for all LLM clients
    │
    ├── prompts/                # every prompt template, no business logic
    │   ├── triage.py
    │   ├── specialist.py
    │   └── relevance.py
    │
    ├── api/v1/                 # FastAPI routers
    │   ├── router.py
    │   ├── containers.py       # CRUD + watcher lifecycle
    │   ├── documents.py        # ingest .pdf/.docx into namespaces
    │   ├── actions.py          # approve/deny pending fixes
    │   └── ws_logs.py          # WebSocket live stream
    │
    ├── services/               # the architecture itself
    │   │
    │   ├── ingestion/          # TIER 0 + 1
    │   │   ├── metrics_collector.py
    │   │   ├── state_inspector.py
    │   │   └── episode_builder.py     ★ sliding-window
    │   │
    │   ├── triage/             # TIER 2
    │   │   └── triage_agent.py
    │   │
    │   ├── specialists/        # TIER 3
    │   │   ├── base.py         (shared scaffold)
    │   │   ├── router.py
    │   │   ├── network_agent.py
    │   │   ├── oom_agent.py
    │   │   ├── disk_agent.py
    │   │   ├── dependency_agent.py
    │   │   ├── config_agent.py
    │   │   └── application_agent.py
    │   │
    │   ├── rag/                # TIER 4
    │   │   ├── embedder.py
    │   │   ├── retriever.py
    │   │   ├── relevance_scorer.py    ★ CRAG-style judge
    │   │   ├── adaptive_rag.py        ★ multi-call loop
    │   │   ├── web_search.py
    │   │   └── fallback_ladder.py
    │   │
    │   ├── decision/           # TIER 5
    │   │   ├── confidence_calibrator.py
    │   │   └── approval_gate.py
    │   │
    │   ├── execution/          # TIER 6
    │   │   ├── allow_list.py   (safety wall)
    │   │   └── action_manager.py
    │   │
    │   ├── verification/       # TIER 7
    │   │   └── verifier_agent.py      ★ closed-loop learning
    │   │
    │   ├── orchestrator/       # glue
    │   │   ├── state.py        (LangGraph state)
    │   │   ├── graph.py        (triage + specialist nodes)
    │   │   ├── watcher.py      (per-container thread)
    │   │   └── watcher_manager.py
    │   │
    │   └── broadcast/
    │       └── ws_broadcaster.py      (thread-safe WS)
    │
    └── static/
        └── index.html          (live monitor UI)
```

---

## How each tier maps to a folder

| Tier | What it does                          | Where it lives                          |
| ---- | ------------------------------------- | --------------------------------------- |
| 0    | Read logs, metrics, state             | `services/ingestion/`                   |
| 1    | Build a `LogEpisode` (windowed)       | `services/ingestion/episode_builder.py` |
| 2    | Triage: error? category? severity?    | `services/triage/`                      |
| 3    | Specialist dispatch                   | `services/specialists/`                 |
| 4    | Adaptive RAG (retrieve→judge→retry)   | `services/rag/`                         |
| 5    | Confidence gate (auto vs human)       | `services/decision/`                    |
| 6    | Safe execution (allow-list)           | `services/execution/`                   |
| 7    | Verifier + closed-loop RAG enrichment | `services/verification/`                |
| glue | LangGraph wiring + watcher threads    | `services/orchestrator/`                |

---

## Setup

### Prerequisites
- Python 3.11+
- [UV](https://docs.astral.sh/uv/) (`pip install uv`)
- Docker Desktop or Docker Engine (the daemon socket must be reachable)
- Postgres 16+ with the `pgvector` extension *(or just use docker-compose, see below)*
- [Ollama](https://ollama.ai) running locally with a small model (e.g. `ollama pull qwen2.5:3b`)
- A [Groq](https://console.groq.com) API key (free tier is fine)

### Local development

```bash
# 1. Clone and enter the project
cd docker-error-fixer-v2

# 2. Configure environment
cp .env.example .env
# then edit .env — fill in GROQ_API_KEY

# 3. Start Postgres+pgvector (the easy way)
docker compose up -d postgres

# 4. Install dependencies
uv sync

# 5. (Optional) Pre-create tables and HNSW index
uv run python -m scripts.init_db

# 6. Run the API
uv run uvicorn app.main:app --reload
```

Open <http://localhost:8000>.

### Production (single container, all-in-one)

```bash
docker compose up --build
```

This builds the app image, brings up Postgres+pgvector, and mounts the host
Docker socket so the watcher can observe containers running on the host.

---

## Adding knowledge to RAG

Each specialist has its own namespace. Add a curated PDF or DOCX with known
fixes for a category:

```bash
curl -X POST http://localhost:8000/api/v1/documents/ \
  -F "namespace=oom" \
  -F "document_meta=oom-runbook-2024" \
  -F "file=@oom-runbook.pdf"
```

Valid namespaces: `network`, `oom`, `disk`, `dependency`, `config`,
`application`, `general`.

The verifier writes **successful** fixes back into the appropriate
namespace automatically — this is the closed-loop enrichment.

---

## Adding a container to watch

```bash
curl -X POST http://localhost:8000/api/v1/containers/ \
  -H "Content-Type: application/json" \
  -d '{"name":"my-api","enabled":true}'
```

The watcher thread starts immediately. Open the UI to see live log events,
analysis decisions, fix suggestions, and approval prompts streaming in.

---

## What's different from v1

| Aspect                  | v1 (proof of concept)                  | v2 (this project)                       |
| ----------------------- | -------------------------------------- | --------------------------------------- |
| Analysis unit           | one log line                           | **windowed episode + metrics + state**  |
| Triage                  | implicit in main agent                 | **dedicated lightweight model**         |
| Agents                  | one generalist                         | **6 category specialists** + router     |
| RAG                     | one-shot retrieval                     | **adaptive multi-call with CRAG judge** |
| Confidence              | LLM raw output                         | **source-aware calibration**            |
| Verification            | none                                   | **verifier agent + closed-loop RAG**    |
| ORM Base classes        | 3 separate `declarative_base()` calls  | **one shared `Base`**                   |
| Cross-thread broadcasts | `asyncio.run()` inside thread (broken) | `run_coroutine_threadsafe` (correct)    |
| Config                  | bare `os.getenv`                       | `pydantic-settings`                     |
| API versioning          | flat                                   | `/api/v1/...`                           |

---

## Chat assistant

A conversational interface (the **Chat** tab in the UI) lets you operate the
whole system in natural language. It is a tool-calling agent over the main
LLM that can:

- create containers with **port maps, volume maps, env vars, restart policy**
- start / stop / restart / remove containers
- list containers and read their logs
- register containers for monitoring (watch / unwatch)
- read and change the log-capture window + decision settings

Example prompts:

> "run an nginx container named web, map port 8080 to 80, and watch it"
> "create postgres:16 as db, map 5432, set POSTGRES_PASSWORD=secret, mount ./data to /var/lib/postgresql/data"
> "switch the capture window to 10 seconds and 10 lines"
> "show me the last 20 log lines from web"

Each action the assistant takes is shown inline as a tool step, so you can
see exactly what it did. Conversations are persisted in two **new** tables
(`chat_sessions`, `chat_messages`) — the monitor and its tables are untouched.

API: `POST /api/v1/chat/sessions`, `GET /api/v1/chat/sessions`,
`GET /api/v1/chat/sessions/{id}/messages`,
`POST /api/v1/chat/sessions/{id}/messages`,
`DELETE /api/v1/chat/sessions/{id}`.

Tool definitions live in `app/services/chat/tools.py`; the agent loop is in
`app/services/chat/agent.py`.

---

## Evaluation

The project ships with a full evaluation harness under `evaluation/`
(see `evaluation/README.md` for the methodology in detail).

```bash
# Offline — feeds labelled scenarios through the real pipeline (no Docker)
uv run python -m evaluation.run --mode simulate

# Ablation — disables one novel component at a time, prints comparison table
uv run python -m evaluation.run --mode ablation

# End-to-end — spawns real failing containers, lets the live system fix them
uv run python -m evaluation.run --mode inject --base-url http://localhost:8000

# Remove injected containers afterwards
uv run python -m evaluation.run --mode cleanup
```

Metrics produced: detection recall, false-positive rate, classification
accuracy, RAG source mix, adaptive-RAG iterations, resolution rate, MTTR,
and Expected Calibration Error (ECE). The **ablation table** quantifies
each ★ contribution by measuring the drop when it is switched off.

---

## Runtime-configurable log capture

The Tier-1 windowing is adjustable **without a restart** — either via the
settings drawer in the UI (gear icon) or the API:

```bash
# inspect current settings
curl http://localhost:8000/api/v1/settings/

# switch to a 10-second window, 10-line budget
curl -X PATCH http://localhost:8000/api/v1/settings/ \
  -H "Content-Type: application/json" \
  -d '{"EPISODE_WINDOW_SECONDS":10,"EPISODE_WINDOW_LINES":10,"EPISODE_WINDOW_MODE":"hybrid"}'
```

`EPISODE_WINDOW_MODE` selects which threshold triggers an episode:
`time` (every N seconds), `lines` (every N lines), or `hybrid` (whichever
comes first). `EPISODE_COOLDOWN_SECONDS` suppresses repeat fixes for the
same recurring error.

---

## Container management API

| Method | Path | Purpose |
|--------|------|---------|
| `GET`  | `/api/v1/containers/` | registered containers + live watch state |
| `GET`  | `/api/v1/containers/_available` | containers running on the host |
| `POST` | `/api/v1/containers/` | register a container |
| `DELETE` | `/api/v1/containers/{name}` | unregister + stop watching |
| `POST` | `/api/v1/containers/{name}/watch` | start the watcher |
| `POST` | `/api/v1/containers/{name}/unwatch` | stop the watcher |

All of these are wired into the UI sidebar: pick a host container from the
dropdown to add it, then start/stop/remove it inline per row.

---

## Citing in your proposal

The four research-novel contributions (★) and their file locations:

1. **Windowed multi-modal episodes** — `services/ingestion/episode_builder.py`
2. **Triage-then-specialist dispatch** — `services/triage/` + `services/specialists/router.py`
3. **Adaptive RAG with relevance scoring** — `services/rag/adaptive_rag.py` + `relevance_scorer.py`
4. **Verifier-driven closed-loop learning** — `services/verification/verifier_agent.py`

Each of these is independently ablation-testable — you can disable one at a
time and measure the change in resolution rate, which is exactly what you'd
want for your evaluation chapter.
