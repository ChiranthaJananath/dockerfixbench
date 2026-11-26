"""
WebSocket authentication by ticket.

`/ws/stream` carries every container's logs and every decision the system
makes, so it needs what the REST surface has. It cannot have it the same way:
the browser WebSocket API cannot set request headers, so there is nowhere to
put X-API-Key.

So the key buys a ticket over HTTP and the socket presents it in the query
string. A ticket in a URL lands in proxy logs and browser history, so it is
made nearly worthless: single use, sixty seconds, and no authority beyond
opening one socket. These tests are mostly about that worthlessness.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.security import (API_KEY_HEADER, WS_TICKET_TTL_SECONDS,
                               consume_ws_ticket, issue_ws_ticket)

KEY = "s3cret-eval-key"


@pytest.fixture
def client(monkeypatch):
    """The real v1 router, so the wiring is what ships."""
    import app.core.security as security
    from app.api.v1.router import router
    from app.core.config import settings

    settings.API_KEY = KEY
    # A fresh store per test: a ticket minted by one test must not open a
    # socket in another.
    monkeypatch.setattr(security, "_ws_tickets", {})

    app = FastAPI()
    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


def fetch_ticket(client) -> str:
    response = client.post("/api/v1/ws-ticket", headers={API_KEY_HEADER: KEY})
    assert response.status_code == 200, response.text
    return response.json()["ticket"]


# ----------------------------------------------------------------------
# Minting
# ----------------------------------------------------------------------


def test_minting_a_ticket_needs_the_api_key(client):
    assert client.post("/api/v1/ws-ticket").status_code == 401
    assert client.post("/api/v1/ws-ticket",
                       headers={API_KEY_HEADER: "wrong"}).status_code == 401


def test_a_minted_ticket_says_how_long_it_lives(client):
    body = client.post("/api/v1/ws-ticket",
                       headers={API_KEY_HEADER: KEY}).json()

    assert body["expires_in"] == WS_TICKET_TTL_SECONDS == 60
    assert len(body["ticket"]) >= 32, "long enough not to be guessed"


def test_each_ticket_is_different(client):
    assert fetch_ticket(client) != fetch_ticket(client)


# ----------------------------------------------------------------------
# Spending
# ----------------------------------------------------------------------


def test_a_ticket_opens_the_socket(client):
    ticket = fetch_ticket(client)

    with client.websocket_connect(f"/api/v1/ws/stream?ticket={ticket}") as ws:
        assert ws is not None


def test_a_ticket_cannot_be_used_twice(client):
    """
    Single use is what makes a ticket in a log harmless: by the time anyone
    reads it, the page has already spent it.
    """
    ticket = fetch_ticket(client)

    with client.websocket_connect(f"/api/v1/ws/stream?ticket={ticket}"):
        pass

    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect(f"/api/v1/ws/stream?ticket={ticket}"):
            pass
    assert excinfo.value.code == 1008


def test_no_ticket_is_refused(client):
    with pytest.raises(WebSocketDisconnect) as excinfo:
        with client.websocket_connect("/api/v1/ws/stream"):
            pass

    assert excinfo.value.code == 1008, "policy violation"


def test_a_made_up_ticket_is_refused(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/ws/stream?ticket=hunter2"):
            pass


def test_the_legacy_per_container_socket_is_guarded_too(client):
    """
    Two routes stream logs; protecting one of them protects nothing.
    """
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/ws/logs/anything"):
            pass

    ticket = fetch_ticket(client)
    with client.websocket_connect(
            f"/api/v1/ws/logs/anything?ticket={ticket}") as ws:
        assert ws is not None


def test_a_rejected_socket_is_closed_before_it_is_accepted():
    """
    The order matters: accepting first and closing after would stream
    whatever the broadcaster sent in between.
    """
    import inspect

    import app.api.v1.ws_logs as ws_logs

    source = inspect.getsource(ws_logs.stream_ws)
    assert source.index("_authorised(ws)") < source.index("ws.accept()")

    guard = inspect.getsource(ws_logs._authorised)
    assert "ws.close(" in guard
    assert "ws.accept(" not in guard, "the guard must never accept the socket"


# ----------------------------------------------------------------------
# Expiry
# ----------------------------------------------------------------------


def test_an_expired_ticket_is_refused(monkeypatch):
    import app.core.security as security

    monkeypatch.setattr(security, "_ws_tickets", {})

    clock = {"t": 1000.0}
    monkeypatch.setattr(security.time if hasattr(security, "time") else security,
                        "_unused", None, raising=False)

    import time as real_time

    monkeypatch.setattr(real_time, "monotonic", lambda: clock["t"])

    ticket, ttl = issue_ws_ticket()
    clock["t"] += ttl - 1
    assert consume_ws_ticket(ticket) is True, "still inside the window"

    ticket, ttl = issue_ws_ticket()
    clock["t"] += ttl + 1
    assert consume_ws_ticket(ticket) is False, "past the window"


def test_expired_tickets_do_not_accumulate(monkeypatch):
    """
    The store is swept on every mint and every spend, so a page left open
    overnight does not leave a pile of dead tickets in memory.
    """
    import time as real_time

    import app.core.security as security

    monkeypatch.setattr(security, "_ws_tickets", {})
    clock = {"t": 0.0}
    monkeypatch.setattr(real_time, "monotonic", lambda: clock["t"])

    for _ in range(5):
        issue_ws_ticket()
    assert len(security._ws_tickets) == 5

    clock["t"] += WS_TICKET_TTL_SECONDS + 1
    issue_ws_ticket()
    assert len(security._ws_tickets) == 1, "only the fresh one survives"


# ----------------------------------------------------------------------
# No key configured
# ----------------------------------------------------------------------


def test_without_an_api_key_the_socket_needs_no_ticket(client):
    """
    Mirrors require_api_key: with no key there is nothing to buy a ticket
    with, and startup has already made the operator acknowledge that the
    whole surface is open.
    """
    from app.core.config import settings

    settings.API_KEY = ""

    with client.websocket_connect("/api/v1/ws/stream") as ws:
        assert ws is not None


# ----------------------------------------------------------------------
# The UI side
# ----------------------------------------------------------------------


def test_the_page_fetches_a_ticket_before_connecting():
    from pathlib import Path

    html = Path("app/static/index.html").read_text(encoding="utf-8")

    assert "async function wsTicket()" in html
    assert '`${API}/api/v1/ws-ticket`' in html
    assert "?ticket=${encodeURIComponent(ticket)}" in html
    # the ticket request goes through the wrapped fetch, so it carries the key
    assert "fetch(`${API}/api/v1/ws-ticket`" in html
    # and the ticket is obtained before the socket is built
    assert html.index("const ticket = await wsTicket();") < \
        html.index("const ws = new WebSocket(url);")


def test_a_reconnect_gets_a_fresh_ticket():
    """
    Tickets are single use, so a reconnect that reused one would silently
    stop reconnecting.
    """
    from pathlib import Path

    html = Path("app/static/index.html").read_text(encoding="utf-8")

    connect = html[html.index("async function connectWS()"):]
    connect = connect[:connect.index("\n}")]
    assert "setTimeout(connectWS," in connect, "reconnect re-enters connectWS"
    assert connect.count("await wsTicket()") == 1
