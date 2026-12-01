"""Agent service: chat sessions with streaming, persistence and incident reports."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from typing import AsyncIterator

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage
from sqlalchemy import select

from intellimaintain.agent import offline
from intellimaintain.agent import tools as T
from intellimaintain.agent.llm import LLMInfo, create_llm
from intellimaintain.agent.rag import KnowledgeStore
from intellimaintain.common.config import Settings
from intellimaintain.db.database import session_scope
from intellimaintain.db.models import Alert, ChatMessage
from intellimaintain.services.alerts import alert_to_dict

log = logging.getLogger("agent")

INCIDENT_PROMPT = """Write a short incident analysis for the maintenance team about this alert.

Alert: {title}
Details: {message}

Machine data (live status, trends, maintenance history) and relevant knowledge-base excerpts are below. Use only this information.

Structure the answer in Markdown with these bold headings: **Assessment**, **Probable cause**, **Evidence**, **Recommended actions** (numbered, most urgent first), **Urgency**. Keep it under 200 words and cite knowledge sources in square brackets.

DATA:
{data}"""


def _text_of(chunk) -> str:
    content = chunk.content
    if isinstance(content, str):
        return content
    out = []
    for block in content or []:
        if isinstance(block, dict) and block.get("type") == "text":
            out.append(block.get("text", ""))
        elif isinstance(block, str):
            out.append(block)
    return "".join(out)


class AgentService:
    def __init__(self, settings: Settings, pipeline=None):
        self.s = settings
        self.knowledge = KnowledgeStore(settings)
        T.ctx.knowledge = self.knowledge
        T.ctx.pipeline = pipeline
        self.info: LLMInfo = create_llm(settings)
        self.graph = None
        if self.info.llm is not None:
            from intellimaintain.agent.graph import build_graph

            self.graph = build_graph(self.info.llm)
        self._report_lock = threading.Semaphore(1)
        self._last_report: dict[str, float] = {}
        threading.Thread(target=self.knowledge.initialise, daemon=True, name="rag-index").start()

    @property
    def status(self) -> dict:
        return {"provider": self.info.provider, "model": self.info.model, "mode": "llm" if self.graph else "offline",
                "error": self.info.error, "knowledge_ready": self.knowledge.ready.is_set(),
                "knowledge_chunks": self.knowledge.doc_count, "embeddings": self.knowledge.embedding_name,
                "vector_store": self.knowledge.backend, "tools": [t.name for t in T.ALL_TOOLS]}

    # ------------------------------------------------------------------ chat
    def _save(self, session_id: str, username: str, role: str, content: str, tool_calls=None) -> None:
        with session_scope() as db:
            db.add(ChatMessage(session_id=session_id, username=username, role=role, content=content,
                               tool_calls=tool_calls or [], provider=self.info.provider))

    async def chat(self, message: str, session_id: str | None, username: str) -> AsyncIterator[dict]:
        session_id = session_id or uuid.uuid4().hex
        T.ctx.username = username
        yield {"type": "session", "session_id": session_id, "provider": self.info.provider, "model": self.info.model}
        await asyncio.to_thread(self._save, session_id, username, "user", message)

        if self.graph is None:
            async for ev in self._offline(message, session_id, username):
                yield ev
            return

        text_parts: list[str] = []
        trace: list[dict] = []
        streamed_ids: set = set()
        config = {"configurable": {"thread_id": session_id}, "recursion_limit": 30}
        try:
            async for mode, chunk in self.graph.astream({"messages": [HumanMessage(content=message)]}, config,
                                                        stream_mode=["messages", "updates"]):
                if mode == "messages":
                    msg, meta = chunk
                    if meta.get("langgraph_node") != "agent" or not isinstance(msg, AIMessage):
                        continue
                    if isinstance(msg, AIMessageChunk):
                        streamed_ids.add(msg.id)
                    elif msg.id in streamed_ids:
                        continue  # full message after its streamed chunks - already sent
                    token = _text_of(msg)
                    if token:
                        text_parts.append(token)
                        yield {"type": "token", "content": token}
                elif mode == "updates":
                    for node, update in chunk.items():
                        if not update:
                            continue
                        if node == "retrieve":
                            yield {"type": "sources", "sources": sorted(set(update.get("sources", [])))}
                        for m in update.get("messages", []):
                            if isinstance(m, AIMessage) and m.tool_calls:
                                for tc in m.tool_calls:
                                    trace.append({"name": tc["name"], "args": tc["args"]})
                                    yield {"type": "tool_start", "name": tc["name"], "args": tc["args"]}
                                if text_parts and not text_parts[-1].endswith("\n"):
                                    text_parts.append("\n\n")
                                    yield {"type": "token", "content": "\n\n"}
                            elif isinstance(m, ToolMessage):
                                yield {"type": "tool_end", "name": m.name, "preview": str(m.content)[:240]}
        except Exception as exc:
            log.exception("LLM agent failed - answering in offline mode")
            yield {"type": "error", "message": f"{self.info.provider} request failed: {exc}. Falling back to offline analysis."}
            async for ev in self._offline(message, session_id, username):
                yield ev
            return
        answer = "".join(text_parts).strip()
        await asyncio.to_thread(self._save, session_id, username, "assistant", answer, trace)
        yield {"type": "done", "content": answer, "tool_calls": trace}

    async def _offline(self, message: str, session_id: str, username: str) -> AsyncIterator[dict]:
        answer, trace = await asyncio.to_thread(offline.answer, message)
        for t in trace:
            yield {"type": "tool_start", "name": t["name"], "args": t["args"]}
            yield {"type": "tool_end", "name": t["name"], "preview": ""}
        words = answer.split(" ")
        for i in range(0, len(words), 6):   # stream in small chunks for a consistent UX
            yield {"type": "token", "content": " ".join(words[i:i + 6]) + (" " if i + 6 < len(words) else "")}
            await asyncio.sleep(0.01)
        await asyncio.to_thread(self._save, session_id, username, "assistant", answer, trace)
        yield {"type": "done", "content": answer, "tool_calls": trace}

    def history(self, session_id: str) -> list[dict]:
        with session_scope() as db:
            rows = db.scalars(select(ChatMessage).where(ChatMessage.session_id == session_id)
                              .order_by(ChatMessage.id)).all()
            return [{"role": r.role, "content": r.content, "tool_calls": r.tool_calls, "created_at": r.created_at}
                    for r in rows]

    def sessions(self, username: str) -> list[dict]:
        with session_scope() as db:
            rows = db.scalars(select(ChatMessage).where(ChatMessage.username == username, ChatMessage.role == "user")
                              .order_by(ChatMessage.id.desc()).limit(300)).all()
            seen, out = set(), []
            for r in rows:
                if r.session_id not in seen:
                    seen.add(r.session_id)
                    out.append({"session_id": r.session_id, "title": r.content[:80], "updated_at": r.created_at})
            return out[:30]

    # ------------------------------------------------------------------ incident reports
    def request_incident_report(self, alert_id: int) -> None:
        if not self.s.agent_auto_incident_reports:
            return
        threading.Thread(target=self._incident_report, args=(alert_id,), daemon=True, name="incident-report").start()

    def _incident_report(self, alert_id: int) -> None:
        with session_scope() as db:
            alert = db.get(Alert, alert_id)
            if alert is None:
                return
            a = alert_to_dict(alert)
        key = a["machine_id"] or a["device_id"] or "plant"
        if time.time() - self._last_report.get(f"{key}:{a['rule']}", 0) < 120:
            return
        self._last_report[f"{key}:{a['rule']}"] = time.time()
        with self._report_lock:
            summary = ""
            if self.info.llm is not None:
                try:
                    import json

                    if a["machine_id"]:
                        data = {"status": T.machine_status(a["machine_id"]), "trends": T.sensor_trends(a["machine_id"], 2),
                                "history": T.maintenance_history(a["machine_id"], 4),
                                "knowledge": T.knowledge_search(a["message"], a["machine_id"])}
                    else:
                        data = {"security": T.security_events(6, a["device_id"]),
                                "knowledge": T.knowledge_search("security incident response " + a["title"])}
                    prompt = INCIDENT_PROMPT.format(title=a["title"], message=a["message"],
                                                    data=json.dumps(data, default=str)[:24000])
                    result = self.info.llm.invoke([HumanMessage(content=prompt)])
                    summary = _text_of(result).strip()
                except Exception as exc:
                    log.warning("LLM incident report failed (%s) - using offline template", exc)
            if not summary:
                summary = offline.incident_report(a)
            with session_scope() as db:
                alert = db.get(Alert, alert_id)
                if alert is None:
                    return
                alert.ai_summary = summary
                db.flush()
                payload = alert_to_dict(alert)
                self.knowledge.index_alert(alert)
            if T.ctx.pipeline:
                T.ctx.pipeline.bus.publish("alert_updated", payload)
            log.info("incident report attached to alert %s", alert_id)
