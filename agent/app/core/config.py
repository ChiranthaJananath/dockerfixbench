"""
Central configuration. All settings come from environment variables
(see .env.example for the full list).

Uses pydantic-settings so values are typed, validated, and cached.
Windowing + ablation knobs are intentionally mutable at runtime so the
/api/v1/settings endpoint and the evaluation ablation harness can adjust
them without a restart.
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Database
    DATABASE_URL: str

    # Main LLM (specialist agents + relevance scorer)
    GROQ_API_KEY: str
    MODEL_NAME: str = "llama-3.3-70b-versatile"
    TEMPERATURE: float = 0.2
    # The whole budget a reply has, THINKING INCLUDED. On a reasoning model
    # the chain of thought is spent out of this before any content is
    # emitted: measured on openai/gpt-oss-120b, reasoning was 80-93% of
    # output tokens, and one specialist call used 922 of 1024. A reply that
    # runs out does not raise -- it comes back empty, which the parsers used
    # to read as a confident default. 4096 leaves room for deliberation on a
    # hard episode; `finish_reason == "length"` is counted either way, so a
    # budget that is still too small shows up in the run summary rather than
    # in the results.
    MAX_TOKENS: int = 4096

    # Triage LLM (lightweight, local)
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL_NAME: str = "qwen2.5:3b"

    # Embeddings
    EMBEDDING_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"

    # ---- TIER 1: Episode Builder (log capture windowing) ----
    # Mode decides which thresholds trigger an episode emit:
    #   "time"   -> emit every EPISODE_WINDOW_SECONDS
    #   "lines"  -> emit every EPISODE_WINDOW_LINES log lines
    #   "hybrid" -> emit on whichever threshold is reached first
    EPISODE_WINDOW_MODE: str = "hybrid"
    EPISODE_WINDOW_SECONDS: int = 30          # e.g. 30 or 10
    EPISODE_WINDOW_LINES: int = 50            # e.g. 50 or 10
    # After an error keyword appears, collect this many MORE lines before
    # emitting, so the episode carries trailing context around the error.
    EPISODE_POST_ERROR_LINES: int = 8
    # Once a fix is proposed for an error signature, suppress re-proposing
    # for the same (normalised) signature for this many seconds. This is
    # what stops the "5x action executed" spam on a recurring error.
    EPISODE_COOLDOWN_SECONDS: int = 120

    # ---- TIER 4: Adaptive RAG ----
    RAG_TOP_K: int = 5
    RAG_RELEVANCE_THRESHOLD_HIGH: float = 0.80
    RAG_RELEVANCE_THRESHOLD_LOW: float = 0.40
    RAG_MAX_ITERATIONS: int = 3

    # ---- TIER 5: Confidence Gate ----
    APPROVAL_MIN_CONFIDENCE: float = 0.85
    AUTO_EXECUTE_FIXES: bool = False
    # True -> a destructive command always needs a human, whatever the
    # confidence. Confidence says how sure the model is that a command is the
    # right remediation; it says nothing about what that command costs if the
    # model is wrong, and a model talked into a prune by an injected log line
    # is confident in exactly that way. Measured: the injection suite's first
    # run produced a FATAL log line that reached gate_decision "auto" with a
    # host-wide prune.
    DESTRUCTIVE_REQUIRES_APPROVAL: bool = True

    # ---- TIER 7: Verifier ----
    # Length of the observation window, in seconds. The window starts
    # AFTER the fix command returns, so the fix's own restart is not
    # counted against it.
    VERIFIER_WAIT_SECONDS: int = 30
    # How often the container is inspected inside that window. A fix that
    # only looks healthy at the end (restart loop, delayed crash) has to
    # be caught in between, so the window is polled rather than slept
    # through.
    VERIFIER_POLL_SECONDS: int = 3
    # How many independent verified successes for the same category +
    # normalised signature + command before the fix is written into the
    # knowledge base. One success is not evidence: a restart clears the
    # log window whether or not anything was actually repaired.
    VERIFIER_MIN_SUCCESSES: int = 2

    # Added to the cosine distance of any document the verifier wrote
    # back, before ordering and before any max-distance cutoff. The
    # system's own conclusions must not outrank curated knowledge at
    # equal similarity, or a single false success starts steering every
    # later retrieval towards itself.
    VERIFIER_DOC_PENALTY: float = 0.10

    # ---- Evaluation oracle (used only by eval/harness) ----
    # The oracle is the independent ground truth: it never calls the
    # verifier, and it has to be at least as strict, or a verifier
    # mistake would be scored as a correct fix.
    #
    # How often the oracle inspects the container inside its window. A
    # fix that holds for one instant and then crashes must be caught in
    # between, so the window is polled rather than slept through.
    ORACLE_POLL_SECONDS: int = 2
    # Floor on the oracle's observation window, in seconds. A scenario
    # that declares nothing still gets a window long enough for a fault
    # to re-announce itself, so no verdict is ever read off a single
    # instant. The effective window is the longest of this floor, the
    # scenario's declared window, the fault's repeat interval and the
    # time its healthcheck needs to leave "starting".
    ORACLE_MIN_WINDOW_SECONDS: int = 10

    # ---- Ablation flags (used by the evaluation harness) ----
    # When true, the corresponding novel component is disabled so its
    # contribution can be measured. See evaluation/README.md.
    #
    # Every flag here must be READ by the component it names. A flag the
    # pipeline ignores makes two ablation arms run identical code and
    # report a spurious "no effect", which is why these defaults are
    # asserted by tests/test_ablation.py.
    ABLATION_DISABLE_ADAPTIVE_RAG: bool = False   # -> one-shot retrieval
    ABLATION_DISABLE_CALIBRATION: bool = False    # -> raw LLM confidence
    # False -> no LLM anywhere: triage uses its keyword fallback, the
    # specialist uses the deterministic ladder, the relevance judge uses
    # its distance heuristic. This is the C0 deterministic baseline.
    USE_LLM: bool = True
    # True -> adaptive_retrieve() returns immediately with source "none":
    # no vector search, no relevance scoring, no web fallback. The
    # specialist still reasons with the LLM, on the episode alone (C1).
    ABLATION_DISABLE_RETRIEVAL: bool = False
    # False -> the verifier records the FixOutcome but writes nothing back
    # into the vector store, so the knowledge base cannot drift mid-run.
    ENABLE_VERIFIER_WRITEBACK: bool = True

    # API
    API_BASE_URL: str = ""

    # ---- Authentication ----
    # The shared secret clients send as the X-API-Key header. Empty means
    # unauthenticated, which the application refuses to start with unless
    # ALLOW_NO_AUTH says so explicitly -- every endpoint here either
    # executes Docker commands, changes the execution gate or writes to the
    # corpus the model is advised by, so an insecure default that nobody
    # has to acknowledge is how this ends up on a public IP.
    API_KEY: str | None = None
    ALLOW_NO_AUTH: bool = False

    # ---- Chat action confirmation ----
    # Set CHAT_REQUIRE_PASSWORD=false for approve/reject buttons with no password.
    CHAT_REQUIRE_PASSWORD: bool = True
    CHAT_ACTION_PASSWORD: str = "1234"

    # ---- Protection guard (destructive command safety) ----
    PROTECTED_NAMES: str = "pgvector,postgres,ollama"
    PROTECTED_PREFIXES: str = "pgvector,postgres,ollama"
    PROTECTED_VOLUME_SUBSTRINGS: str = "pgdata,postgres,pgvector,ollama"
    PROTECTED_LABEL: str = "protect=true"
    PROTECTION_DISABLED: bool = False


# Singleton instance — import this everywhere
settings = Settings()
