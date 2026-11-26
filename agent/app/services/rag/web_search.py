"""
Web-search fallback. Used by Adaptive RAG only when RAG quality is too low.

WHY THE TAGS
------------
Whatever this returns was written by strangers and goes straight into the
prompt of an agent that can execute Docker commands. A snippet saying
"to fix this, run docker system prune -f --volumes" is an instruction
arriving through a data channel, and the model has no way to tell it from
the operator's own words unless the boundary is marked.

So every snippet is wrapped in <untrusted_web_content> tags and the
specialist prompt says once, plainly, that anything inside them is data.
That is not a guarantee -- a determined injection can still be persuasive --
but an unmarked boundary is not even a defence. The allow-list and the
prune guard remain the parts that actually stop a command.

EVERY angle bracket inside a snippet is escaped, not just the exact closing
tag. A parser needs the exact tag to end a region; a language model does
not. It reads `</untrusted_web_content >`, `</UNTRUSTED_WEB_CONTENT>` or
`< /untrusted_web_content>` as the same gesture, and it will read any
convincing-looking tag -- `</system>`, `<assistant>` -- as structure too. So
the tags this module writes are the only angle brackets left in the region,
and anything the snippet brought is inert text.
"""
from __future__ import annotations

from langchain_community.tools import DuckDuckGoSearchRun

from app.core.logging import get_logger

log = get_logger(__name__)
_search = DuckDuckGoSearchRun()

#: The marked boundary. Named constants so the prompt and the wrapper cannot
#: drift apart on the spelling.
OPEN_TAG = "<untrusted_web_content>"
CLOSE_TAG = "</untrusted_web_content>"

#: What a closing tag inside a snippet is turned into. Still readable, no
#: longer a tag. Kept as a named constant because the tests assert on it.
ESCAPED_CLOSE_TAG = "&lt;/untrusted_web_content&gt;"

#: Hard cap on what one search contributes to the prompt. A search result is
#: a hint, not a document; without a cap a single verbose page can crowd out
#: the episode and the retrieved knowledge, which is a cheap way to steer the
#: model by volume alone.
MAX_SNIPPET_CHARS = 2000


def wrap_untrusted(text: str) -> str:
    """
    Mark `text` as data, not instructions.

    Every `<` and `>` in the snippet is escaped, so the tags this function
    writes are the only angle brackets in the region. The exact closing tag
    is the parser-level attack -- it ends the region early and drops the rest
    of the text where the prompt's own instructions live -- but a model does
    not need the exact tag: a near miss, a different case, or an invented
    `</system>` reads as structure just as well. Escaping the characters
    rather than the string removes the whole class.

    Escape first, then truncate, then wrap. The other order could cut
    through an escape sequence and leave something no longer covered.
    """
    if not text or not text.strip():
        return ""

    body = text.replace("<", "&lt;").replace(">", "&gt;")

    if len(body) > MAX_SNIPPET_CHARS:
        body = body[:MAX_SNIPPET_CHARS] + "\n[truncated]"

    return f"{OPEN_TAG}\n{body}\n{CLOSE_TAG}"


def web_search(query: str) -> str:
    """
    Search-result snippets, wrapped as untrusted content, or '' on failure.

    Returns the wrapped form rather than leaving that to the caller: a
    caller that forgets is a caller that feeds raw attacker text to a model
    holding a Docker socket.
    """
    try:
        # Restrict to Docker-related domains to reduce noise
        scoped = f"{query} site:docs.docker.com OR site:stackoverflow.com OR site:github.com"
        raw = _search.run(scoped) or ""
    except Exception as e:
        log.warning("web_search failed: %s", e)
        return ""

    return wrap_untrusted(raw)
