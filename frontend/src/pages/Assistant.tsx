import clsx from "clsx";
import { BookOpen, Bot, MessageSquarePlus, Wrench } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ChatPanel, type ChatMsg } from "../components/ChatPanel";
import { api } from "../lib/api";
import { timeAgo } from "../lib/format";
import { useFetch } from "../lib/hooks";

const SUGGESTIONS = [
  "Give me a plant overview",
  "Which machine needs attention first and why?",
  "Why is MTR-101 unhealthy and what should we do?",
  "Show the vibration trend of FAN-401 over the last 6 hours",
  "Were there any security incidents today?",
  "What is the bearing replacement procedure?",
];

interface AgentStatus {
  provider: string; model: string; mode: string; error: string; knowledge_ready: boolean;
  knowledge_chunks: number; embeddings: string; vector_store: string; tools: string[];
}

export default function Assistant() {
  const [params, setParams] = useSearchParams();
  const initialQ = params.get("q");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [initial, setInitial] = useState<ChatMsg[]>([]);
  const [chatKey, setChatKey] = useState(0);
  const { data: status } = useFetch<AgentStatus>("/api/agent/status", []);
  const { data: sessions, reload } = useFetch<{ session_id: string; title: string; updated_at: string }[]>("/api/agent/sessions", [sessionId]);

  const openSession = async (id: string) => {
    const rows = await api<{ role: "user" | "assistant"; content: string; tool_calls: { name: string }[] }[]>(`/api/agent/sessions/${id}`);
    setInitial(rows.map((r) => ({ role: r.role, content: r.content, tools: r.tool_calls?.map((t) => ({ name: t.name, done: true })) })));
    setSessionId(id);
    setChatKey((k) => k + 1);
    if (initialQ) setParams({});
  };
  const newChat = () => {
    setInitial([]);
    setSessionId(null);
    setChatKey((k) => k + 1);
    if (initialQ) setParams({});
  };

  return (
    <div className="flex flex-col h-[calc(100dvh-7.5rem)] min-h-[520px]">
      <div className="flex flex-wrap items-end justify-between gap-3 mb-4">
        <div>
          <h1 className="text-xl font-semibold">AI diagnostic assistant</h1>
          <p className="text-sm text-ink-2 mt-0.5">LangGraph agent with retrieval-augmented generation over manuals, maintenance history and live predictions</p>
        </div>
        {status && (
          <div className="flex flex-wrap gap-2 text-xs">
            <span className={clsx("inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1",
              status.mode === "llm" ? "border-line text-ink-2" : "border-warning/60 text-warning-ink bg-warning-soft")}>
              <Bot size={13} /> {status.mode === "llm" ? `${status.provider} · ${status.model}` : "Offline analysis mode (no LLM key configured)"}
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-ink-2">
              <BookOpen size={13} /> {status.knowledge_ready ? `${status.knowledge_chunks} knowledge chunks · ${status.vector_store}` : "Indexing knowledge…"}
            </span>
            <span className="inline-flex items-center gap-1.5 rounded-full border border-line px-2.5 py-1 text-ink-2">
              <Wrench size={13} /> {status.tools.length} tools
            </span>
          </div>
        )}
      </div>
      <div className="flex-1 min-h-0 grid md:grid-cols-[15rem_1fr] gap-4">
        <aside className="card hidden md:flex flex-col min-h-0">
          <div className="p-3 border-b border-line">
            <button className="btn w-full justify-center" onClick={newChat}><MessageSquarePlus size={15} /> New conversation</button>
          </div>
          <div className="flex-1 overflow-y-auto p-2 space-y-0.5">
            {!sessions?.length && <p className="text-xs text-muted p-2">Your conversations appear here.</p>}
            {sessions?.map((s) => (
              <button key={s.session_id} onClick={() => openSession(s.session_id)}
                className={clsx("w-full text-left rounded-lg px-2.5 py-2 hover:bg-surface-2", s.session_id === sessionId && "bg-surface-2")}>
                <p className="text-sm text-ink line-clamp-2">{s.title}</p>
                <p className="text-[11px] text-muted">{timeAgo(s.updated_at)}</p>
              </button>
            ))}
          </div>
        </aside>
        <div className="card min-h-0 flex flex-col overflow-hidden">
          <ChatPanel key={chatKey} sessionId={sessionId} initial={initial} suggestions={SUGGESTIONS}
            autoSend={chatKey === 0 ? initialQ : null}
            onSession={(id) => { setSessionId(id); window.setTimeout(reload, 800); }} />
        </div>
      </div>
      {status?.mode !== "llm" && status && (
        <p className="text-[11px] text-muted mt-2">
          Add ANTHROPIC_API_KEY (or GROQ_API_KEY / OPENAI_API_KEY, or run Ollama) to backend/.env and restart the API for full conversational answers.
          Offline mode uses the same tools and knowledge retrieval with template-based answers.
        </p>
      )}
    </div>
  );
}
