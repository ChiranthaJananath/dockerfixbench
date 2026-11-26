"""
WebSocket broadcaster.

Background watcher threads use `broadcast_threadsafe()` to push events to
all connected UI clients. This wraps the asyncio loop properly so we don't
get the "asyncio.run() called from inside a thread" failure mode.

Two kinds of subscriber:
  - per-container : registered under a container name
  - global ("*")  : receives EVERY container's events

The global channel is what lets the new UI keep one socket open and never
lose logs when the operator switches between containers.

Every outgoing payload is stamped with its `container` so a global client
can route events into per-container buffers.
"""
from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

from app.core.logging import get_logger

log = get_logger(__name__)

GLOBAL = "*"

# channel -> set[WebSocket]   (channel is a container name OR "*")
_listeners: dict[str, set[WebSocket]] = defaultdict(set)

# Set by main.py at startup
_main_loop: asyncio.AbstractEventLoop | None = None


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _main_loop
    _main_loop = loop


def register_client(channel: str, ws: WebSocket) -> None:
    _listeners[channel].add(ws)


def unregister_client(channel: str, ws: WebSocket) -> None:
    _listeners[channel].discard(ws)


async def broadcast(container_name: str, payload: dict[str, Any]) -> None:
    """Async send to per-container subscribers AND global subscribers."""
    payload = {"container": container_name, **payload}
    msg = json.dumps(payload, ensure_ascii=False)

    for channel in (container_name, GLOBAL):
        for ws in list(_listeners[channel]):
            try:
                await ws.send_text(msg)
            except Exception:
                _listeners[channel].discard(ws)


def broadcast_threadsafe(container_name: str, payload: dict[str, Any]) -> None:
    """Safe to call from background threads."""
    if _main_loop is None:
        log.warning("broadcast: main loop not set; dropping event")
        return
    try:
        asyncio.run_coroutine_threadsafe(
            broadcast(container_name, payload), _main_loop,
        )
    except Exception as e:
        log.warning("broadcast threadsafe failed: %s", e)
