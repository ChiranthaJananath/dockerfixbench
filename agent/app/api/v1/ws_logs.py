"""
WebSocket endpoints.

  /ws/stream                  -> global: receives EVERY container's events
  /ws/logs/{container_name}   -> single container (kept for compatibility)

The new UI uses /ws/stream so switching containers never drops a socket
and no events are lost.

AUTHENTICATION
--------------
These sockets carry every container's logs and every decision the system
makes, so they need the same protection as the REST surface -- but the
browser WebSocket API cannot set request headers, so X-API-Key has nowhere
to go.

Instead the key buys a ticket over HTTP (POST /api/v1/ws-ticket, which IS
behind the key) and the socket presents it as ?ticket=. A ticket in a URL
is worth little, so it is made nearly worthless: single use, sixty seconds,
and no authority beyond opening one socket.

An unticketed socket is rejected before `accept()`, so nothing is ever
streamed to it.
"""
import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from app.core.logging import get_logger
from app.core.security import (consume_ws_ticket, issue_ws_ticket,
                               ws_auth_required)
from app.services.broadcast.ws_broadcaster import (
    GLOBAL,
    register_client,
    unregister_client,
)

log = get_logger(__name__)
router = APIRouter(tags=["websocket"])

#: Included with the API-key dependency (see api/v1/router.py), so only a
#: caller who already holds the key can mint a ticket.
ticket_router = APIRouter(tags=["websocket"])


@ticket_router.post("/ws-ticket")
def create_ws_ticket() -> dict:
    """Mint a single-use, short-lived ticket for one WebSocket connection."""
    ticket, ttl = issue_ws_ticket()
    return {"ticket": ticket, "expires_in": ttl}


async def _authorised(ws: WebSocket) -> bool:
    """
    Spend the ticket in the query string, or close the socket.

    Closed with 1008 (policy violation) WITHOUT accepting first, so a
    rejected client never receives a single event.
    """
    if not ws_auth_required():
        return True

    if consume_ws_ticket(ws.query_params.get("ticket")):
        return True

    log.warning("ws: rejected a connection with a missing or spent ticket")
    await ws.close(code=status.WS_1008_POLICY_VIOLATION)
    return False


async def _keepalive(ws: WebSocket, channel: str):
    """
    Shared keep-alive loop. Sends a periodic ping so idle proxies don't drop
    the socket. Any send failure (client already gone) ends the loop cleanly
    instead of bubbling up as an unhandled ASGI exception.
    """
    register_client(channel, ws)
    try:
        while True:
            await asyncio.sleep(30)
            try:
                await ws.send_text('{"type":"ping"}')
            except Exception:
                # Client disconnected between pings — stop quietly.
                break
    except WebSocketDisconnect:
        pass
    except Exception as e:
        log.debug("ws keepalive ended: %s", e)
    finally:
        unregister_client(channel, ws)


@router.websocket("/ws/stream")
async def stream_ws(ws: WebSocket):
    """Global stream — one socket, all containers."""
    if not await _authorised(ws):
        return
    await ws.accept()
    await _keepalive(ws, GLOBAL)


@router.websocket("/ws/logs/{container_name}")
async def logs_ws(ws: WebSocket, container_name: str):
    """Single-container stream (legacy)."""
    if not await _authorised(ws):
        return
    await ws.accept()
    await _keepalive(ws, container_name)
