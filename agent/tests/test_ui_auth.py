"""
The web UI's half of the API key.

There is no JavaScript runtime here, so these are structural checks on the
served page. They are still worth having: the three ways this goes wrong --
a call site that forgets the header, the key parked in localStorage, and a
rejected key that leaves the page silently broken -- are all visible in the
source.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

INDEX = Path("app/static/index.html")


@pytest.fixture(scope="module")
def html() -> str:
    return INDEX.read_text(encoding="utf-8")


def test_every_api_call_goes_through_the_wrapper(html):
    """
    The native fetch is saved once and used only inside the wrapper. Any
    other reference to it would be a request that skips the header.
    """
    assert "const nativeFetch = window.fetch.bind(window);" in html
    assert "window.fetch = async function" in html

    # the wrapper body is the only place the native fetch is called
    body = html[html.index("window.fetch = async function"):]
    body = body[:body.index("\n};")]
    assert body.count("nativeFetch(") == 2, "one pass-through, one send()"
    assert html.count("nativeFetch(") == 2

    # and the wrapper is defined before the first call site
    first_call = re.search(r"await fetch\(|= await fetch\(|r = await fetch\(", html)
    assert first_call is not None
    assert html.index("window.fetch = async function") < first_call.start()


def test_the_header_is_sent_on_api_requests(html):
    assert 'opts.headers.set("X-API-Key", apiKey)' in html
    # scoped to the API, so a static asset request does not carry the key
    assert 'if (!url.includes("/api/v1/")) return nativeFetch(input, init);' in html


def test_the_key_is_never_written_to_web_storage(html):
    """
    This page talks to an endpoint that executes Docker commands. A key in
    web storage outlives the tab, outlives the person who typed it, and is
    readable by anything later injected into this origin.
    """
    assert "localStorage" not in html.replace(
        "NOT localStorage or sessionStorage", "")
    assert "sessionStorage" not in html.replace(
        "NOT localStorage or sessionStorage", "")
    assert "document.cookie" not in html
    assert "let apiKey = null;" in html


def test_the_key_is_never_put_in_a_url(html):
    """
    A key in a query string lands in server logs, proxy logs and the
    browser's history.
    """
    for pattern in ("api_key=", "apiKey=", "?key=", "&key="):
        assert pattern not in html, pattern


def test_it_asks_once_and_asks_again_only_after_a_rejection(html):
    assert "function promptForApiKey(" in html
    assert "if (!apiKey) promptForApiKey();" in html

    assert "if (response.status === 401)" in html
    assert "That key was rejected." in html
    # one retry, not a loop
    assert html.count("if (apiKey) response = await send();") == 1


def test_a_concurrent_refresh_does_not_double_prompt(html):
    """
    Several requests fire on page load. If two come back 401, the second
    must reuse the key the first one just obtained instead of asking again.
    """
    assert "const used = apiKey;" in html
    assert "if (apiKey === used){" in html


def test_the_page_still_says_which_header_it_sends(html):
    """
    The name is a contract between this file and app/core/security.py.
    """
    from app.core.security import API_KEY_HEADER

    assert API_KEY_HEADER in html


def test_the_websocket_is_still_the_known_gap(html):
    """
    `new WebSocket` cannot carry a header, so the log stream stays
    unauthenticated for now. Recorded here too, so the UI side of the gap
    is not forgotten either.
    """
    assert "new WebSocket(" in html
    ws_line = next(line for line in html.splitlines() if "new WebSocket(" in line)
    assert "X-API-Key" not in ws_line
