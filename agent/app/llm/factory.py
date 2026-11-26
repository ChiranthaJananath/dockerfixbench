"""
LLM factory. Centralises every LLM client used by the pipeline so we have:
  - one place to swap models,
  - one place to set temperatures,
  - one place to mock for tests.

Every role (triage, specialist, relevance judge) runs on the local Ollama
model named by OLLAMA_MODEL_NAME at OLLAMA_BASE_URL, so a model comparison
changes the whole pipeline's LLM and nothing else.
"""
from functools import lru_cache

from langchain_ollama import ChatOllama

from app.core.config import settings


def chat_kwargs(temperature: float) -> dict:
    """
    The arguments every chat client in this project is built with.

    One place, for one reason: `max_tokens` is the whole budget a reasoning
    model has, and thinking is spent out of it before any content is emitted.
    The judge used to be built with 256 while the specialist got
    `MAX_TOKENS`; on a reasoning model (gpt-oss, o-series, R1) the judge ran
    out mid-thought and returned EMPTY content, which the scorer read as
    "nothing is relevant". Every client now gets the same budget.

    Provider-independent on purpose: `model`, `temperature` and `max_tokens`
    are the provider-neutral names; `_ollama` maps `max_tokens` onto
    Ollama's `num_predict`.
    """
    return {
        "model": settings.OLLAMA_MODEL_NAME,
        "temperature": temperature,
        "max_tokens": settings.MAX_TOKENS,
    }


def _ollama(kwargs: dict) -> ChatOllama:
    return ChatOllama(
        model=kwargs["model"],
        temperature=kwargs["temperature"],
        num_predict=kwargs["max_tokens"],
        base_url=settings.OLLAMA_BASE_URL,
    )


@lru_cache(maxsize=1)
def get_triage_llm() -> ChatOllama:
    """Tier 2 LLM: classification only. Deterministic."""
    return _ollama(chat_kwargs(0.0))


@lru_cache(maxsize=1)
def get_main_llm() -> ChatOllama:
    """Tier 3/4 LLM: used by the specialist agents."""
    return _ollama(chat_kwargs(settings.TEMPERATURE))


@lru_cache(maxsize=1)
def get_judge_llm() -> ChatOllama:
    """
    Relevance-scoring LLM (Tier 4 — CRAG-style judge).

    Temperature 0 because the scoring decision must be stable, and the full
    token budget because a truncated judge does not fail -- it returns
    nothing, and nothing reads as "irrelevant".
    """
    return _ollama(chat_kwargs(0.0))
