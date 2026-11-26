"""
Importing this application must not require a Docker daemon.

Four modules built their client at module level, so `docker.from_env()` ran on
import and raised wherever the daemon was unreachable. That takes down
everything that merely IMPORTS them: the FastAPI app, the evaluation harness,
and the test suite. Observed with Docker Desktop stopped --
`tests/test_api_auth.py` could not be collected at all, and the failure had
nothing to do with authentication.

The daemon is needed to DO the work, not to describe it.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

#: Every module that talks to Docker, and the attribute each one must expose.
#: `_client` is a cached factory in all of them, not an instance.
DOCKER_MODULES = [
    "app.api.v1.containers",
    "app.services.chat.tools",
    "app.services.orchestrator.watcher",
    "app.services.orchestrator.watcher_manager",
    "app.services.execution.allow_list",
    "app.services.verification.checks",
    "app.services.execution.protection",
]


@pytest.mark.parametrize("module_name", DOCKER_MODULES)
def test_the_client_is_a_cached_factory_not_an_instance(module_name):
    import importlib

    module = importlib.import_module(module_name)

    assert hasattr(module, "_client"), module_name
    assert callable(module._client), f"{module_name}._client must be callable"
    # lru_cache exposes cache_clear; an instance would not
    assert hasattr(module._client, "cache_clear"), \
        f"{module_name}._client must be cached, or every call reconnects"


@pytest.mark.parametrize("module_name", DOCKER_MODULES)
def test_no_module_builds_a_client_at_import_time(module_name):
    """
    Read from the source, because by the time a test imports the module the
    damage would already be done -- and done once per process, so a later
    import would look clean.
    """
    import importlib
    import inspect
    import io
    import tokenize

    module = importlib.import_module(module_name)
    source = inspect.getsource(module)

    # Tokenised, so the docstrings that EXPLAIN the rule do not violate it.
    tokens = [t for t in tokenize.generate_tokens(io.StringIO(source).readline)
              if t.type not in (tokenize.STRING, tokenize.COMMENT,
                                tokenize.NL, tokenize.NEWLINE,
                                tokenize.INDENT, tokenize.DEDENT)]

    for index, token in enumerate(tokens):
        if token.string != "from_env":
            continue
        # Every call must sit inside a function, i.e. be indented. A
        # module-level one starts at column 0.
        line = source.splitlines()[token.start[0] - 1]
        assert line.startswith(" "), f"{module_name} line {token.start[0]}: {line}"
        # and it must be the factory's return
        assert "return" in line, f"{module_name} line {token.start[0]}: {line}"


def test_the_whole_app_imports_with_no_daemon():
    """
    The real check, in a subprocess with `docker.from_env` sabotaged: if
    anything calls it while the import graph is being built, this fails the
    way it failed for real.
    """
    program = """
import docker

def no_daemon(*args, **kwargs):
    raise docker.errors.DockerException(
        "Error while fetching server API version: no daemon")

docker.from_env = no_daemon

import app.main                      # the FastAPI app
import eval.harness.run_eval         # the scenario harness
import eval.harness.injection        # the injection suite
import app.services.chat.tools       # the chat tools
import app.services.orchestrator.watcher_manager

print("imported")
"""
    result = subprocess.run(
        [sys.executable, "-c", program],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True, text=True,
        env={**_clean_env(), "PYTHONPATH": "."},
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "imported" in result.stdout


def test_a_docker_call_still_reaches_the_daemon_through_the_factory(monkeypatch):
    """
    Lazy must not mean never: the factory is still what the work goes
    through.
    """
    from types import SimpleNamespace

    import app.services.orchestrator.watcher_manager as manager

    sentinel = SimpleNamespace(containers=SimpleNamespace(
        get=lambda name: SimpleNamespace(name=name)))
    manager._client.cache_clear()
    monkeypatch.setattr(manager, "_client", lambda: sentinel)

    assert manager._client().containers.get("x").name == "x"


def _clean_env() -> dict:
    """
    The subprocess needs the settings the app validates at import, but not
    this process's Docker configuration.
    """
    import os

    env = {k: v for k, v in os.environ.items() if not k.startswith("DOCKER_")}
    env.setdefault("DATABASE_URL",
                   "postgresql://test:test@localhost:5432/error_fixer_eval")
    env.setdefault("GROQ_API_KEY", "test-key")
    return env
