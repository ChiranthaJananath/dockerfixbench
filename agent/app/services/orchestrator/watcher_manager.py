"""
Start, stop, and list watcher threads. One thread per enabled container.
"""
from __future__ import annotations

from functools import lru_cache

from threading import Event, Lock, Thread

import docker
from docker.errors import NotFound
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.container import Container
from app.services.orchestrator.watcher import watch_container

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


_watchers: dict[str, dict] = {}   # name -> {thread, stop_event}
_lock = Lock()


def start_enabled(db: Session) -> None:
    """Start watchers for every container marked enabled. Call once at startup."""
    rows = db.query(Container).filter(Container.enabled.is_(True)).all()
    for row in rows:
        start(row.name)


def start(name: str) -> None:
    with _lock:
        existing = _watchers.get(name)
        if existing and existing["thread"].is_alive():
            log.info("already watching: %s", name)
            return
        # clean up dead thread
        if existing:
            _watchers.pop(name, None)

    try:
        _client().containers.get(name)  # verify it exists
    except NotFound:
        log.warning("cannot start watcher for %s: container not found", name)
        return

    stop_event = Event()
    t = Thread(
        target=_runner,
        args=(name, stop_event),
        daemon=True,
        name=f"watcher-{name}",
    )
    with _lock:
        _watchers[name] = {"thread": t, "stop_event": stop_event}
    t.start()
    log.info("watcher thread spawned: %s", name)


def stop(name: str) -> None:
    with _lock:
        entry = _watchers.get(name)
        if not entry:
            return
        stop_event = entry["stop_event"]
        thread = entry["thread"]

    stop_event.set()
    thread.join(timeout=3)

    with _lock:
        _watchers.pop(name, None)
    log.info("watcher stopped: %s", name)


def list_active() -> dict[str, bool]:
    with _lock:
        return {name: w["thread"].is_alive() for name, w in _watchers.items()}


def _runner(name: str, stop_event: Event) -> None:
    try:
        watch_container(name, stop_event)
    finally:
        with _lock:
            entry = _watchers.get(name)
            if entry and entry["stop_event"] is stop_event:
                _watchers.pop(name, None)
        log.info("watcher cleaned up: %s", name)
