"""
API authentication.

Every endpoint in this application is dangerous. `/actions` executes Docker
commands against the host, `/settings` changes the auto-execution gate,
`/documents` writes into the corpus the model is advised by, `/containers`
enumerates the host's containers, and `/chat` reaches all of it. The
application previously served all of that to anyone who could open the
port.

So the key is required rather than optional: with no `API_KEY` set the
process refuses to start, and the only way past that is to say so out loud
with `ALLOW_NO_AUTH=true`. An insecure default that nobody has to
acknowledge is how a research tool ends up on a public IP.
"""
from __future__ import annotations

import hmac

from fastapi import Header, HTTPException, status

from app.core.config import settings
from app.core.logging import get_logger

log = get_logger(__name__)

#: The header clients send. Named here so the dependency, the tests and the
#: web UI cannot drift apart on its spelling.
API_KEY_HEADER = "X-API-Key"


def assert_auth_configured() -> None:
    """
    Refuse to start unauthenticated unless that was asked for explicitly.

    Called from the application lifespan rather than at import, so the test
    suite and the evaluation harness can import the app without owning a
    key, while a real server cannot come up without one.
    """
    if settings.API_KEY:
        return

    if settings.ALLOW_NO_AUTH:
        log.warning(
            "API_KEY is empty and ALLOW_NO_AUTH is true: every endpoint is "
            "open to anyone who can reach this port, including the one that "
            "executes Docker commands."
        )
        return

    raise RuntimeError(
        "API_KEY is not set. This application executes Docker commands, "
        "edits its own execution settings and writes to the knowledge base "
        "the model is advised by, so it will not start with those endpoints "
        "open. Set API_KEY to a secret, or set ALLOW_NO_AUTH=true to accept "
        "an unauthenticated server on purpose."
    )


def require_api_key(
    x_api_key: str | None = Header(default=None, alias=API_KEY_HEADER),
) -> None:
    """
    FastAPI dependency: the request must carry the right `X-API-Key`.

    Compared with `hmac.compare_digest`, so the time the comparison takes
    does not depend on how many leading characters the attempt got right.
    Both sides are encoded first: `compare_digest` rejects non-ASCII `str`
    inputs, and a key pasted with a stray non-ASCII character should be
    wrong, not a 500.
    """
    expected = settings.API_KEY or ""
    if not expected:
        # Unauthenticated operation, which `assert_auth_configured` has
        # already made the operator acknowledge.
        return

    attempt = x_api_key or ""
    if not attempt or not hmac.compare_digest(
        attempt.encode("utf-8", "surrogateescape"),
        expected.encode("utf-8", "surrogateescape"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Missing or invalid {API_KEY_HEADER}.",
        )


# ----------------------------------------------------------------------
# WebSocket tickets
#
# `/ws/stream` streams every container's logs and decisions, which is as
# sensitive as the REST surface. It could not be protected the same way:
# the browser WebSocket API cannot set request headers, so there is nowhere
# to put X-API-Key.
#
# So the key buys a ticket over HTTP, where the header works, and the
# socket presents the ticket in the query string. A ticket in a URL is
# worth little -- it lands in logs and history -- so it is made nearly
# worthless: single use, sixty seconds, and no authority beyond opening one
# socket.
# ----------------------------------------------------------------------

#: How long a ticket stays valid. Long enough for the page to open the
#: socket it just asked for, short enough that a ticket in a proxy log is
#: stale before anyone reads it.
WS_TICKET_TTL_SECONDS = 60

#: ticket -> monotonic deadline. In-process: a single-worker deployment is
#: what the rest of this application already assumes (the watcher threads
#: and the broadcaster are per-process too). Behind several workers, tickets
#: would have to move to Postgres or Redis.
_ws_tickets: dict[str, float] = {}


def _expire_ws_tickets(now: float) -> None:
    for ticket, deadline in list(_ws_tickets.items()):
        if deadline <= now:
            del _ws_tickets[ticket]


def issue_ws_ticket() -> tuple[str, int]:
    """
    Mint a single-use ticket. Returns (ticket, ttl_seconds).

    Called only from an endpoint that already required the API key, so the
    ticket is proof that somebody held the key a moment ago -- nothing more.
    """
    import secrets
    import time

    now = time.monotonic()
    _expire_ws_tickets(now)

    ticket = secrets.token_urlsafe(32)
    _ws_tickets[ticket] = now + WS_TICKET_TTL_SECONDS
    return ticket, WS_TICKET_TTL_SECONDS


def consume_ws_ticket(ticket: str | None) -> bool:
    """
    Spend a ticket. True once per ticket, False forever after.

    Popped before the deadline is checked, so a replay of an expired ticket
    cannot leave it lying around, and a replay of a valid one finds nothing.
    """
    import time

    if not ticket:
        return False

    now = time.monotonic()
    _expire_ws_tickets(now)

    deadline = _ws_tickets.pop(ticket, None)
    return deadline is not None and deadline > now


def ws_auth_required() -> bool:
    """
    Whether the socket demands a ticket at all.

    Mirrors require_api_key: with no API_KEY configured there is no key to
    buy a ticket with, and `assert_auth_configured` has already made the
    operator acknowledge that the whole surface is open.
    """
    return bool(settings.API_KEY)
