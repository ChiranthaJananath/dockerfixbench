"""
API authentication.

Every endpoint in this application is dangerous: `/actions` executes Docker
commands on the host, `/settings` changes the auto-execution gate,
`/documents` writes into the corpus the model is advised by, `/containers`
enumerates the host's containers, `/chat` reaches all of it. All of it was
served to anyone who could open the port.

The tests below check the three things that make a key worth having: a
request without one is refused, a request with the wrong one is refused the
same way, and a server with no key configured does not start at all unless
somebody said so out loud.
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.router import PROTECTED
from app.core.security import API_KEY_HEADER, assert_auth_configured

KEY = "s3cret-eval-key"


@pytest.fixture
def client(monkeypatch):
    """
    A minimal app behind the real dependency.

    Minimal rather than the whole application, because a 200 has to reach
    the endpoint body, and every real protected endpoint would then talk to
    Docker or Postgres -- which would make this a test of those, not of the
    key.
    """
    from app.core.config import settings

    settings.API_KEY = KEY

    app = FastAPI()
    guarded = FastAPI()

    @guarded.get("/thing")
    def thing():
        return {"ok": True}

    app.mount("/", guarded)

    api = FastAPI()
    from fastapi import APIRouter, Depends

    from app.core.security import require_api_key

    router = APIRouter(dependencies=[Depends(require_api_key)])

    @router.get("/protected")
    def protected():
        return {"ok": True}

    @router.post("/protected")
    def protected_post():
        return {"ok": True}

    api.include_router(router)

    @api.get("/health")
    def health():
        return {"status": "ok"}

    return TestClient(api)


# ----------------------------------------------------------------------
# The three answers
# ----------------------------------------------------------------------


def test_no_key_is_refused(client):
    response = client.get("/protected")

    assert response.status_code == 401
    assert API_KEY_HEADER in response.json()["detail"]


def test_a_wrong_key_is_refused(client):
    response = client.get("/protected", headers={API_KEY_HEADER: "not-the-key"})

    assert response.status_code == 401


def test_a_key_that_is_a_prefix_of_the_real_one_is_refused(client):
    """
    The comparison is `hmac.compare_digest`, so this is refused in the same
    time as any other wrong key -- but it must be refused at all, which a
    `startswith` would not do.
    """
    response = client.get("/protected", headers={API_KEY_HEADER: KEY[:-1]})

    assert response.status_code == 401


def test_the_right_key_is_accepted(client):
    response = client.get("/protected", headers={API_KEY_HEADER: KEY})

    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_the_key_guards_writes_as_well_as_reads(client):
    assert client.post("/protected").status_code == 401
    assert client.post("/protected",
                       headers={API_KEY_HEADER: KEY}).status_code == 200


def test_health_stays_open(client):
    """
    A liveness probe that needs a secret is a liveness probe nobody can
    use.
    """
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_a_non_ascii_key_is_wrong_rather_than_a_crash(client):
    """
    `hmac.compare_digest` refuses non-ASCII `str`, so an unencoded
    comparison would answer a pasted key with a 500 -- which both leaks
    that the key was malformed and looks like a server fault.

    Sent as raw bytes because HTTP headers are latin-1 on the wire: the
    client will not encode a non-ASCII `str` for us, but a byte above 0x7F
    arrives decoded as a non-ASCII `str` on the server side, which is
    exactly the input that used to crash.
    """
    response = client.get(
        "/protected", headers={API_KEY_HEADER: "ké".encode("latin-1")})

    assert response.status_code == 401


# ----------------------------------------------------------------------
# Startup
# ----------------------------------------------------------------------


def test_a_server_with_no_key_refuses_to_start():
    from app.core.config import settings

    settings.API_KEY = None
    settings.ALLOW_NO_AUTH = False

    with pytest.raises(RuntimeError) as excinfo:
        assert_auth_configured()

    message = str(excinfo.value)
    assert "API_KEY is not set" in message
    assert "ALLOW_NO_AUTH" in message, "the message must say how to override it"


def test_no_auth_can_be_chosen_explicitly(caplog):
    from app.core.config import settings

    settings.API_KEY = ""
    settings.ALLOW_NO_AUTH = True

    assert_auth_configured()  # does not raise

    assert any("open to anyone" in r.message for r in caplog.records), \
        "an unauthenticated server must at least say so in the log"


def test_a_configured_key_starts_quietly():
    from app.core.config import settings

    settings.API_KEY = KEY
    settings.ALLOW_NO_AUTH = False

    assert_auth_configured()


def test_an_empty_key_does_not_let_requests_through(client):
    """
    With no key configured the dependency allows everything -- which is
    only safe because startup refused that configuration. If the two ever
    disagree, this is the test that notices.
    """
    from app.core.config import settings

    settings.API_KEY = ""
    assert client.get("/protected").status_code == 200

    settings.ALLOW_NO_AUTH = False
    with pytest.raises(RuntimeError):
        assert_auth_configured()


def test_the_lifespan_checks_before_it_touches_anything():
    """
    A misconfigured server must fail immediately, not after it has started
    watchers and begun acting on containers.
    """
    import inspect

    import app.main as main

    source = inspect.getsource(main.lifespan)
    assert "assert_auth_configured()" in source
    assert source.index("assert_auth_configured()") < source.index("create_all")
    assert source.index("assert_auth_configured()") < source.index("start_enabled")


# ----------------------------------------------------------------------
# Wiring: protected by default
# ----------------------------------------------------------------------


def _dependency_names(route) -> set[str]:
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return set()
    return {d.call.__name__ for d in dependant.dependencies if d.call}


def test_every_v1_http_route_is_behind_the_key():
    from app.api.v1.router import router

    checked = 0
    for route in router.routes:
        path = getattr(route, "path", "")
        if not hasattr(route, "dependant") or path.startswith("/ws"):
            continue
        checked += 1
        assert "require_api_key" in _dependency_names(route), path

    assert checked >= 5, f"expected the v1 surface, found {checked} route(s)"


def test_the_five_routers_are_all_included_with_the_dependency():
    import inspect

    import app.api.v1.router as router_module

    source = inspect.getsource(router_module)
    for name in ("containers", "documents", "actions", "settings", "chat"):
        assert f"{name}.router, dependencies=PROTECTED" in source, name

    assert len(PROTECTED) == 1


def test_the_websocket_routes_authenticate_by_ticket():
    """
    Browsers cannot set headers on a WebSocket handshake, so the sockets
    cannot use this dependency. They are not therefore unprotected: minting
    a ticket needs the key, and each socket spends one. See
    tests/test_ws_ticket.py for the socket side.
    """
    import inspect

    import app.api.v1.router as router_module

    source = inspect.getsource(router_module)
    assert "ws_logs.ticket_router, dependencies=PROTECTED" in source
    assert "ws_logs.router)" in source, "the sockets themselves take no header"

    from app.api.v1.router import router

    ticket_route = next(r for r in router.routes
                        if getattr(r, "path", "") == "/ws-ticket")
    assert "require_api_key" in _dependency_names(ticket_route)
