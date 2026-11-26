"""
LangGraph wiring.

The graph covers Tiers 2 + 3 + 4 only:

  episode  -->  triage_node  -->  (is_error?) --> END
                                     |
                                     +----> specialist_node --> END

Execution (Tier 6) and verification (Tier 7) happen OUTSIDE the graph
because they involve external side-effects (Docker calls, sleep timers,
human approval over WebSocket). The watcher orchestrates those.
"""
from __future__ import annotations

from langgraph.graph import StateGraph, END

from app.services.orchestrator.state import PipelineState
from app.services.specialists.router import get_specialist
from app.services.triage.triage_agent import triage as triage_fn


def _triage_node(state: PipelineState) -> PipelineState:
    episode = state["episode"]
    result = triage_fn(episode)
    return {"triage": result}


def _route_after_triage(state: PipelineState) -> str:
    triage = state.get("triage")
    if triage and triage.is_error:
        return "specialist"
    return "end"


def _specialist_node(state: PipelineState) -> PipelineState:
    episode = state["episode"]
    triage = state["triage"]
    specialist = get_specialist(triage.category)
    proposal = specialist.propose_fix(episode, triage)
    return {"proposal": proposal}


def build_graph():
    g = StateGraph(PipelineState)
    g.add_node("triage", _triage_node)
    g.add_node("specialist", _specialist_node)

    g.set_entry_point("triage")
    g.add_conditional_edges(
        "triage", _route_after_triage,
        {"specialist": "specialist", "end": END},
    )
    g.add_edge("specialist", END)
    return g.compile()
