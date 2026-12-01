"""LangGraph diagnostic agent.

    START ─► retrieve ─► agent ─┬─► tools ─► agent ... (ReAct loop)
                                └─► END

* retrieve : RAG step - semantic search over manuals, machine profiles, maintenance
             history and incident reports, scoped to the machine mentioned in the question
* agent    : LLM with tools; system prompt carries a live fleet snapshot (latest ML
             predictions) plus the retrieved context
* tools    : live data / history / knowledge / work-order tools (agent/tools.py)

Conversation memory is kept per chat session by a LangGraph checkpointer (thread_id).
"""
from __future__ import annotations

from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage, trim_messages
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from intellimaintain.agent import tools as T
from intellimaintain.common.config import get_settings
from intellimaintain.db.models import utcnow
from intellimaintain.ml.physics import FAULT_LABELS

SYSTEM_PROMPT = """You are the IntelliMaintain diagnostic assistant for the maintenance team at {plant}. Engineers ask you about machine health, faults, alerts, cyber-security events and what to do next. Your answers drive real maintenance decisions on the shop floor, so they must be grounded in the plant's data.

Ground rules:
- Every statement about a specific machine (readings, predictions, alerts, history) must come from the live snapshot below or from tool results. If the data is not available, say so plainly rather than estimating.
- For diagnosis or "what should we do" questions, look at the machine's status and recent trends, then consult the knowledge base for causes and procedures. Cite knowledge sources in square brackets, e.g. [02_bearing_failure_modes.md].
- Explain model outputs in plain language: the health index (0-100), probability of failure within 7 days, remaining useful life in operating hours (a planning estimate whose uncertainty is larger early in degradation) and the ISO 10816 vibration zone.
- Recommendations should be concrete and prioritised: what to check, what spares or skills to prepare, and how urgent it is. Mention lockout/tagout when hands-on work is involved.
- Create a work order only when the user explicitly asks for one.
- If a machine's sensor node is blocked or offline, point out that the machine is currently not monitored.
- Write for busy engineers: lead with the answer, then short bullet points with key numbers and units.

Current time (UTC): {now}

Live fleet snapshot (latest ML predictions):
{snapshot}

Knowledge retrieved for the latest question:
{context}"""


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    context: str
    sources: list[str]


def fleet_snapshot() -> str:
    lines = []
    for r in T.fleet_overview()["machines"]:
        head = f"- {r['machine_id']} {r['name']} ({r['location']}, criticality {r['criticality']})"
        if r["failure_probability_7d"] is None:
            lines.append(f"{head}: no prediction yet, sensor node {r['sensor_node_status']}")
            continue
        lines.append(
            f"{head}: {r['status']}, health {r['health_index']}, failure risk 7d {r['failure_probability_7d']:.0%}, "
            f"RUL {r['rul_hours']:.0f} h, fault {FAULT_LABELS.get(r['fault_type'], r['fault_type'])}, "
            f"ISO zone {r['iso_zone']}, open alerts {r['open_alerts']}, sensor node {r['sensor_node_status']}")
    return "\n".join(lines)


def build_graph(llm):
    settings = get_settings()
    tools = T.ALL_TOOLS
    llm_with_tools = llm.bind_tools(tools)

    def retrieve(state: AgentState) -> dict:
        question = next((m.content for m in reversed(state["messages"]) if isinstance(m, HumanMessage)), "")
        if isinstance(question, list):
            question = " ".join(b.get("text", "") for b in question if isinstance(b, dict))
        machine = T.resolve_machine(question)
        docs = T.ctx.knowledge.search(question, k=settings.rag_top_k, machine_id=machine.id if machine else None) \
            if T.ctx.knowledge else []
        blocks, sources = [], []
        for d in docs:
            src = d.metadata.get("source", "?")
            sources.append(src)
            blocks.append(f"[{src}]{' - ' + d.metadata['section'] if d.metadata.get('section') else ''}\n{d.page_content}")
        return {"context": "\n\n".join(blocks) or "(no relevant documents found)", "sources": sources}

    async def agent(state: AgentState, config) -> dict:
        system = SystemMessage(content=SYSTEM_PROMPT.format(
            plant=settings.plant_name, now=utcnow().isoformat(timespec="minutes"),
            snapshot=fleet_snapshot(), context=state.get("context", "")))
        history = trim_messages(state["messages"], max_tokens=40, token_counter=len, strategy="last",
                                start_on="human", include_system=False, allow_partial=False)
        response = await llm_with_tools.ainvoke([system, *history], config)
        return {"messages": [response]}

    g = StateGraph(AgentState)
    g.add_node("retrieve", retrieve)
    g.add_node("agent", agent)
    g.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    g.add_edge(START, "retrieve")
    g.add_edge("retrieve", "agent")
    g.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    g.add_edge("tools", "agent")
    return g.compile(checkpointer=MemorySaver())
