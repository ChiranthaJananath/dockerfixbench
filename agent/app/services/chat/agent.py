"""
Chat agent.

A tool-calling loop over the main LLM, with a HUMAN CONFIRMATION GATE.

  * Read-only tools (listing, logs, settings inspection) run immediately.
  * State-changing tools (create / start / stop / restart / remove / watch /
    unwatch / update settings) are NOT executed here. They are returned as
    `pending` proposals; the API layer stores them and the UI renders an
    Approve / Reject card. Execution happens later in `execute_tool()`,
    called from the resolve endpoint once the user approves.

The execution password is NOT handled in this module at all. It is never sent
to the LLM, never placed in a chat message, and never written to the database
— it is verified in the resolve endpoint and discarded. This is what keeps it
out of the visible chat history.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from app.core.logging import get_logger
from app.llm.factory import get_main_llm
from app.services.chat.tools import TOOLS, TOOLS_BY_NAME

log = get_logger(__name__)

MAX_TOOL_ITERATIONS = 6

#: Tools that only READ state. These run without confirmation.
SAFE_READ_ONLY_TOOLS = {
    "list_containers",
    "container_logs",
    "list_watched",
    "get_capture_settings",
}

#: Friendly one-line descriptions used on the confirmation card.
ACTION_LABELS = {
    "create_container":        "Create and start a new container",
    "start_container":         "Start a container",
    "stop_container":          "Stop a running container",
    "restart_container":       "Restart a container",
    "remove_container":        "Remove a container permanently",
    "watch_container":         "Start monitoring a container",
    "unwatch_container":       "Stop monitoring a container",
    "update_capture_settings": "Change log-capture / decision settings",
}

#: Actions worth flagging as destructive on the card.
DESTRUCTIVE_TOOLS = {"remove_container", "stop_container"}

SYSTEM_PROMPT = """\
You are the operations assistant for "Docker Error Fixer v2", an autonomous
Docker monitoring and self-healing system. You help the user manage Docker
containers and the monitoring system through conversation.

You can:
- create containers (with port maps, volume maps, env vars, restart policy)
- start / stop / restart / remove containers
- list containers and read their logs
- register containers for autonomous error monitoring (watch / unwatch)
- read and change the log-capture window and decision settings

Guidelines:
- When the user asks to create or run something, call the matching tool with
  sensible arguments. Convert ports to "HOST:CONTAINER" strings and volumes
  to "HOST:CONTAINER" strings.
- Prefer taking the action via a tool over only describing it.
- Any action that changes the system is reviewed by the user before it runs.
  Call the tool normally; the system handles the confirmation step for you.
- Never ask the user for a password, and never repeat a password back. The
  approval UI handles authorisation on its own.
- If a request is ambiguous (e.g. no image given), ask one short clarifying
  question instead of guessing.
- Be concise and practical.
"""


@dataclass
class ToolStep:
    tool: str
    args: dict
    result: str


@dataclass
class PendingProposal:
    tool: str
    args: dict
    summary: str


@dataclass
class AgentResult:
    reply: str
    steps: list[ToolStep] = field(default_factory=list)
    pending: list[PendingProposal] = field(default_factory=list)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def describe_action(tool_name: str, args: dict) -> str:
    """Short human-readable sentence for the confirmation card."""
    label = ACTION_LABELS.get(tool_name, f"Run `{tool_name}`")
    name = args.get("name")
    image = args.get("image")

    if tool_name == "create_container" and name and image:
        bits = [f"{label}: `{name}` from image `{image}`"]
        if args.get("ports"):
            bits.append("ports " + ", ".join(args["ports"]))
        if args.get("volumes"):
            bits.append("volumes " + ", ".join(args["volumes"]))
        return " — ".join(bits) + "."
    if name:
        return f"{label}: `{name}`."
    return label + "."


def is_destructive(tool_name: str) -> bool:
    return tool_name in DESTRUCTIVE_TOOLS


def execute_tool(tool_name: str, args: dict) -> str:
    """
    Actually run a tool. Called ONLY after the user has approved (from the
    resolve endpoint), never directly from the conversational loop.
    """
    tool = TOOLS_BY_NAME.get(tool_name)
    if tool is None:
        return f"Unknown tool '{tool_name}'."
    try:
        return str(tool.invoke(args or {}))
    except Exception as e:
        log.exception("tool %s failed", tool_name)
        return f"Tool '{tool_name}' failed: {e}"


# ---------------------------------------------------------------------------
# main loop
# ---------------------------------------------------------------------------

def run_turn(user_text: str, history: list[dict]) -> AgentResult:
    """
    Run one assistant turn.

    Read-only tools execute inline. The first state-changing tool call ends
    the turn and is returned as a pending proposal for user confirmation.
    """
    llm = get_main_llm().bind_tools(TOOLS)

    messages = [SystemMessage(content=SYSTEM_PROMPT)]
    for m in history:
        if m["role"] == "user":
            messages.append(HumanMessage(content=m["content"]))
        elif m["role"] == "assistant":
            messages.append(AIMessage(content=m["content"]))
    messages.append(HumanMessage(content=user_text))

    steps: list[ToolStep] = []

    for _ in range(MAX_TOOL_ITERATIONS):
        try:
            ai = llm.invoke(messages)
        except Exception as e:
            log.exception("chat LLM failed")
            return AgentResult(reply=f"Sorry — the assistant hit an error: {e}", steps=steps)

        messages.append(ai)
        tool_calls = getattr(ai, "tool_calls", None) or []

        if not tool_calls:
            text = ai.content if isinstance(ai.content, str) else str(ai.content)
            return AgentResult(reply=text.strip() or "(no response)", steps=steps)

        # --- split this batch into safe reads vs actions needing approval ---
        needs_approval = [c for c in tool_calls
                          if c.get("name") not in SAFE_READ_ONLY_TOOLS]
        safe_calls = [c for c in tool_calls
                      if c.get("name") in SAFE_READ_ONLY_TOOLS]

        # run the safe reads immediately so the model keeps its context
        for call in safe_calls:
            name = call.get("name")
            args = call.get("args", {}) or {}
            result = execute_tool(name, args)
            steps.append(ToolStep(tool=name, args=args, result=result))
            messages.append(ToolMessage(content=result, tool_call_id=call.get("id", name)))

        # --- confirmation gate --------------------------------------------
        if needs_approval:
            proposals = [
                PendingProposal(
                    tool=c.get("name"),
                    args=c.get("args", {}) or {},
                    summary=describe_action(c.get("name"), c.get("args", {}) or {}),
                )
                for c in needs_approval
            ]
            if len(proposals) == 1:
                reply = f"I'm ready to do this — review and approve it below.\n\n{proposals[0].summary}"
            else:
                listed = "\n".join(f"• {p.summary}" for p in proposals)
                reply = f"I'm ready to run {len(proposals)} actions — review and approve each below.\n\n{listed}"
            return AgentResult(reply=reply, steps=steps, pending=proposals)

        # only safe reads happened — loop so the model can answer with them

    # Ran out of iterations — ask the model for a closing summary.
    try:
        final = llm.invoke(messages + [
            HumanMessage(content="Summarise what you found for me in one or two sentences.")
        ])
        reply = final.content if isinstance(final.content, str) else str(final.content)
    except Exception:
        reply = "Done — check the steps above."
    return AgentResult(reply=reply.strip(), steps=steps)


def summarise_after_execution(tool_name: str, args: dict, result: str) -> str:
    """
    Short assistant reply after an approved action ran. Deterministic — no
    extra LLM call, so approving stays fast and cheap.
    """
    ok = not result.lower().startswith(("failed", "tool '", "unknown tool", "could not"))
    prefix = "Done." if ok else "That didn't work."
    return f"{prefix} {result}".strip()


def suggest_title(user_text: str) -> str:
    """Cheap title from the first user message (no extra LLM call)."""
    t = user_text.strip().replace("\n", " ")
    return (t[:40] + "…") if len(t) > 40 else (t or "New chat")
