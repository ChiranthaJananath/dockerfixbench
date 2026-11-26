"""
Chat agent tools.

These are the actions the chat assistant can take on the user's behalf.
Each is a LangChain `@tool`, so the LLM can call them with structured
arguments. The agent loop in `agent.py` dispatches the calls.

Tool groups:
  Docker lifecycle : create / start / stop / restart / remove / list / logs
  Monitoring       : watch / unwatch / list watched
  Settings         : read + update the log-capture window

Port / volume / env arguments are accepted as simple strings so the LLM
can fill them naturally:
  ports   -> ["8080:80", "5432:5432"]      (HOST:CONTAINER)
  volumes -> ["/data:/var/lib/data", "cfg:/etc/app:ro"]
  env     -> ["KEY=value", "DEBUG=1"]
"""
from __future__ import annotations

from functools import lru_cache

import json

import docker
from docker.errors import APIError, ImageNotFound, NotFound
from langchain_core.tools import tool

from app.core.config import settings as app_settings
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.container import Container
from app.services.orchestrator import watcher_manager

log = get_logger(__name__)
@lru_cache(maxsize=1)
def _client():
    """
    Docker client, built on first use.

    Deliberately lazy: a module-level `docker.from_env()` makes IMPORTING
    this module fail wherever the daemon is unreachable, which takes the
    whole application down with it -- the FastAPI app, the test suite and
    the evaluation harness, none of which need a daemon to be imported.
    Observed: with Docker Desktop stopped, `tests/test_api_auth.py` could
    not even be collected.

    Same pattern as allow_list, checks and protection.
    """
    import docker

    return docker.from_env()


# --------------------------------------------------------------------------
# helpers — convert friendly strings into docker SDK structures
# --------------------------------------------------------------------------
def _parse_ports(ports: list[str] | None) -> dict:
    out: dict = {}
    for p in ports or []:
        p = p.strip()
        if not p:
            continue
        if ":" in p:
            host, container = p.split(":", 1)
        else:
            host = container = p
        proto = "tcp"
        if "/" in container:
            container, proto = container.split("/", 1)
        out[f"{container.strip()}/{proto.strip()}"] = int(host.strip())
    return out


def _parse_volumes(volumes: list[str] | None) -> dict:
    out: dict = {}
    for v in volumes or []:
        parts = [x.strip() for x in v.split(":")]
        if len(parts) < 2:
            continue
        host, container = parts[0], parts[1]
        mode = parts[2] if len(parts) > 2 else "rw"
        out[host] = {"bind": container, "mode": mode}
    return out


def _parse_env(env: list[str] | None) -> dict:
    out: dict = {}
    for e in env or []:
        if "=" in e:
            k, val = e.split("=", 1)
            out[k.strip()] = val.strip()
    return out


# --------------------------------------------------------------------------
# Docker lifecycle
# --------------------------------------------------------------------------
@tool
def create_container(
    image: str,
    name: str,
    ports: list[str] | None = None,
    volumes: list[str] | None = None,
    env: list[str] | None = None,
    command: str | None = None,
    restart_policy: str = "no",
    watch: bool = True,
) -> str:
    """Create and start a new Docker container on the host.

    Args:
        image: Docker image, e.g. "nginx:latest" or "postgres:16".
        name: A unique container name.
        ports: Port maps as "HOST:CONTAINER" strings, e.g. ["8080:80"].
        volumes: Volume maps as "HOST:CONTAINER[:ro|rw]", e.g. ["/data:/var/lib/data"].
        env: Environment vars as "KEY=value" strings.
        command: Optional command to run in the container.
        restart_policy: one of no | always | unless-stopped | on-failure.
        watch: If true, immediately register the container for monitoring.
    """
    try:
        kwargs: dict = {
            "image": image,
            "name": name,
            "detach": True,
            "ports": _parse_ports(ports),
            "volumes": _parse_volumes(volumes),
            "environment": _parse_env(env),
        }
        if command:
            kwargs["command"] = command
        if restart_policy and restart_policy != "no":
            kwargs["restart_policy"] = {"Name": restart_policy}

        container = _client().containers.run(**kwargs)
    except ImageNotFound:
        return f"Image '{image}' not found locally. Pull it first or check the tag."
    except APIError as e:
        return f"Docker API error creating '{name}': {e.explanation or e}"
    except Exception as e:
        return f"Failed to create '{name}': {e}"

    msg = f"Created and started container '{name}' from image '{image}'."
    if watch:
        msg += " " + _register_and_watch(name)
    return msg


@tool
def start_container(name: str) -> str:
    """Start an existing (stopped) Docker container by name."""
    try:
        _client().containers.get(name).start()
        return f"Started container '{name}'."
    except NotFound:
        return f"Container '{name}' not found."
    except Exception as e:
        return f"Failed to start '{name}': {e}"


@tool
def stop_container(name: str) -> str:
    """Stop a running Docker container by name."""
    try:
        _client().containers.get(name).stop()
        return f"Stopped container '{name}'."
    except NotFound:
        return f"Container '{name}' not found."
    except Exception as e:
        return f"Failed to stop '{name}': {e}"


@tool
def restart_container(name: str) -> str:
    """Restart a Docker container by name."""
    try:
        _client().containers.get(name).restart()
        return f"Restarted container '{name}'."
    except NotFound:
        return f"Container '{name}' not found."
    except Exception as e:
        return f"Failed to restart '{name}': {e}"


@tool
def remove_container(name: str, force: bool = True) -> str:
    """Remove a Docker container by name (stops monitoring it too)."""
    try:
        watcher_manager.stop(name)
        _unregister(name)
        _client().containers.get(name).remove(force=force)
        return f"Removed container '{name}' and stopped monitoring it."
    except NotFound:
        return f"Container '{name}' not found."
    except Exception as e:
        return f"Failed to remove '{name}': {e}"


@tool
def list_containers() -> str:
    """List all Docker containers on the host with their status and image."""
    try:
        rows = []
        for c in _client().containers.list(all=True):
            image = c.image.tags[0] if c.image.tags else c.short_id
            rows.append({"name": c.name, "status": c.status, "image": image})
        return json.dumps(rows) if rows else "No containers on the host."
    except Exception as e:
        return f"Failed to list containers: {e}"


@tool
def container_logs(name: str, tail: int = 30) -> str:
    """Read the most recent log lines from a container.

    Args:
        name: Container name.
        tail: How many trailing lines to fetch (default 30).
    """
    try:
        raw = _client().containers.get(name).logs(tail=tail)
        text = raw.decode("utf-8", errors="ignore")
        return text[-3000:] if text else "(no logs)"
    except NotFound:
        return f"Container '{name}' not found."
    except Exception as e:
        return f"Failed to read logs for '{name}': {e}"


# --------------------------------------------------------------------------
# Monitoring (watch list)
# --------------------------------------------------------------------------
@tool
def watch_container(name: str) -> str:
    """Register a container for autonomous error monitoring and start watching it."""
    return _register_and_watch(name)


@tool
def unwatch_container(name: str) -> str:
    """Stop autonomously monitoring a container (does not stop the container)."""
    watcher_manager.stop(name)
    db = SessionLocal()
    try:
        row = db.query(Container).filter(Container.name == name).first()
        if row:
            row.enabled = False
            db.commit()
    finally:
        db.close()
    return f"Stopped monitoring '{name}'."


@tool
def list_watched() -> str:
    """List the containers currently registered for monitoring and whether each is being watched."""
    active = watcher_manager.list_active()
    db = SessionLocal()
    try:
        rows = db.query(Container).all()
        out = [{"name": r.name, "enabled": r.enabled,
                "watching": bool(active.get(r.name, False))} for r in rows]
    finally:
        db.close()
    return json.dumps(out) if out else "No containers are registered for monitoring."


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------
@tool
def get_capture_settings() -> str:
    """Get the current log-capture window settings (mode, seconds, lines, cooldown)."""
    keys = [
        "EPISODE_WINDOW_MODE", "EPISODE_WINDOW_SECONDS", "EPISODE_WINDOW_LINES",
        "EPISODE_POST_ERROR_LINES", "EPISODE_COOLDOWN_SECONDS",
        "APPROVAL_MIN_CONFIDENCE", "AUTO_EXECUTE_FIXES", "VERIFIER_WAIT_SECONDS",
    ]
    return json.dumps({k: getattr(app_settings, k) for k in keys})


@tool
def update_capture_settings(
    window_mode: str | None = None,
    window_seconds: int | None = None,
    window_lines: int | None = None,
    cooldown_seconds: int | None = None,
    approval_min_confidence: float | None = None,
    auto_execute_fixes: bool | None = None,
) -> str:
    """Update log-capture / decision settings at runtime.

    Args:
        window_mode: "time", "lines", or "hybrid".
        window_seconds: time window in seconds (e.g. 10 or 30).
        window_lines: line window (e.g. 10 or 50).
        cooldown_seconds: suppress duplicate fixes for this many seconds.
        approval_min_confidence: 0..1 threshold for auto vs human approval.
        auto_execute_fixes: whether to auto-run high-confidence fixes.
    """
    applied = {}
    if window_mode is not None:
        if window_mode not in ("time", "lines", "hybrid"):
            return "window_mode must be one of: time, lines, hybrid."
        app_settings.EPISODE_WINDOW_MODE = window_mode; applied["window_mode"] = window_mode
    if window_seconds is not None:
        app_settings.EPISODE_WINDOW_SECONDS = int(window_seconds); applied["window_seconds"] = int(window_seconds)
    if window_lines is not None:
        app_settings.EPISODE_WINDOW_LINES = int(window_lines); applied["window_lines"] = int(window_lines)
    if cooldown_seconds is not None:
        app_settings.EPISODE_COOLDOWN_SECONDS = int(cooldown_seconds); applied["cooldown_seconds"] = int(cooldown_seconds)
    if approval_min_confidence is not None:
        app_settings.APPROVAL_MIN_CONFIDENCE = float(approval_min_confidence); applied["approval_min_confidence"] = float(approval_min_confidence)
    if auto_execute_fixes is not None:
        app_settings.AUTO_EXECUTE_FIXES = bool(auto_execute_fixes); applied["auto_execute_fixes"] = bool(auto_execute_fixes)

    if not applied:
        return "No settings were changed (no values provided)."
    return f"Updated settings: {json.dumps(applied)}"


# --------------------------------------------------------------------------
# internal (not exposed as tools)
# --------------------------------------------------------------------------
def _register_and_watch(name: str) -> str:
    db = SessionLocal()
    try:
        row = db.query(Container).filter(Container.name == name).first()
        if not row:
            row = Container(name=name, enabled=True)
            db.add(row)
        else:
            row.enabled = True
        db.commit()
    finally:
        db.close()
    watcher_manager.start(name)
    return f"Now monitoring '{name}'."


def _unregister(name: str) -> None:
    db = SessionLocal()
    try:
        row = db.query(Container).filter(Container.name == name).first()
        if row:
            db.delete(row)
            db.commit()
    finally:
        db.close()


# The list the agent binds to.
TOOLS = [
    create_container, start_container, stop_container, restart_container,
    remove_container, list_containers, container_logs,
    watch_container, unwatch_container, list_watched,
    get_capture_settings, update_capture_settings,
]

TOOLS_BY_NAME = {t.name: t for t in TOOLS}
