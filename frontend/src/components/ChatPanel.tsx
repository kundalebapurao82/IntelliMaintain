import clsx from "clsx";
import { Bot, BookOpen, Loader2, Send, Sparkles, Square, User as UserIcon, Wrench } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { streamChat } from "../lib/api";
import type { ChatEvent } from "../lib/types";
import { Markdown } from "./Markdown";

export interface ChatMsg {
  role: "user" | "assistant";
  content: string;
  tools?: { name: string; done: boolean }[];
  sources?: string[];
  error?: string;
  streaming?: boolean;
}

const TOOL_LABELS: Record<string, string> = {
  get_fleet_overview: "Checked fleet overview",
  get_machine_status: "Read live machine status",
  get_sensor_trends: "Analysed sensor trends",
  get_alerts: "Reviewed alerts",
  get_security_events: "Reviewed security events",
  search_knowledge_base: "Searched knowledge base",
  get_maintenance_history: "Read maintenance history",
  create_work_order: "Created work order",
};

export function ChatPanel({ sessionId, onSession, initial = [], suggestions = [], compact, onProvider, autoSend }: {
  sessionId: string | null;
  autoSend?: string | null;
  onSession?: (id: string) => void;
  initial?: ChatMsg[];
  suggestions?: string[];
  compact?: boolean;
  onProvider?: (p: string) => void;
}) {
  const [messages, setMessages] = useState<ChatMsg[]>(initial);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const sessionRef = useRef<string | null>(sessionId);
  const abortRef = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const autoSent = useRef(false);

  useEffect(() => {
    sessionRef.current = sessionId;
  }, [sessionId]);
  useEffect(() => {
    setMessages(initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initial]);
  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [messages]);

  const patchLast = (fn: (m: ChatMsg) => ChatMsg) =>
    setMessages((prev) => prev.map((m, i) => (i === prev.length - 1 ? fn(m) : m)));

  const send = async (text: string) => {
    const q = text.trim();
    if (!q || busy) return;
    setInput("");
    setBusy(true);
    setMessages((prev) => [...prev, { role: "user", content: q }, { role: "assistant", content: "", tools: [], streaming: true }]);
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      await streamChat(q, sessionRef.current, (e: ChatEvent) => {
        switch (e.type) {
          case "session":
            if (e.session_id && e.session_id !== sessionRef.current) {
              sessionRef.current = e.session_id;
              onSession?.(e.session_id);
            }
            if (e.provider) onProvider?.(e.provider);
            break;
          case "token":
            patchLast((m) => ({ ...m, content: m.content + (e.content || "") }));
            break;
          case "tool_start":
            patchLast((m) => ({ ...m, tools: [...(m.tools || []), { name: e.name || "tool", done: false }] }));
            break;
          case "tool_end":
            patchLast((m) => {
              const tools = [...(m.tools || [])];
              const idx = tools.findIndex((t) => t.name === e.name && !t.done);
              if (idx >= 0) tools[idx] = { ...tools[idx], done: true };
              return { ...m, tools };
            });
            break;
          case "sources":
            patchLast((m) => ({ ...m, sources: e.sources }));
            break;
          case "error":
            patchLast((m) => ({ ...m, error: e.message }));
            break;
          case "done":
            patchLast((m) => ({ ...m, content: e.content || m.content, streaming: false }));
            break;
        }
      }, ctrl.signal);
    } catch (err: any) {
      if (err.name !== "AbortError") patchLast((m) => ({ ...m, error: err.message || "request failed" }));
    } finally {
      patchLast((m) => ({ ...m, streaming: false }));
      setBusy(false);
      abortRef.current = null;
    }
  };

  useEffect(() => {
    if (autoSend && !autoSent.current) {
      autoSent.current = true;
      send(autoSend);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoSend]);

  return (
    <div className="flex flex-col h-full min-h-0">
      <div ref={scroller} className={clsx("flex-1 overflow-y-auto min-h-0 space-y-4", compact ? "p-3" : "p-4 sm:p-5")}>
        {messages.length === 0 && (
          <div className="flex flex-col items-center text-center py-8 px-2">
            <div className="w-11 h-11 rounded-full bg-accent-soft text-accent flex items-center justify-center mb-3"><Sparkles size={20} /></div>
            <p className="font-medium text-ink">Ask about machine health, faults, alerts or security</p>
            <p className="text-xs text-muted mt-1 max-w-sm">Answers are grounded in live sensor data, ML predictions, maintenance history and the plant knowledge base.</p>
            {suggestions.length > 0 && (
              <div className="flex flex-wrap justify-center gap-2 mt-4">
                {suggestions.map((s) => (
                  <button key={s} className="btn btn-sm text-left" onClick={() => send(s)}>{s}</button>
                ))}
              </div>
            )}
          </div>
        )}
        {messages.map((m, i) => (
          <div key={i} className={clsx("flex gap-2.5", m.role === "user" && "flex-row-reverse")}>
            <div className={clsx("shrink-0 w-7 h-7 rounded-full flex items-center justify-center",
              m.role === "user" ? "bg-surface-3 text-ink-2" : "bg-accent-soft text-accent")}>
              {m.role === "user" ? <UserIcon size={15} /> : <Bot size={15} />}
            </div>
            <div className={clsx("min-w-0 max-w-[88%]", m.role === "user" && "text-right")}>
              {m.tools && m.tools.length > 0 && (
                <div className="flex flex-wrap gap-1.5 mb-1.5">
                  {m.tools.map((t, j) => (
                    <span key={j} className="inline-flex items-center gap-1 rounded-full border border-line px-2 py-0.5 text-[11px] text-ink-2 bg-surface-2">
                      {t.done ? <Wrench size={11} /> : <Loader2 size={11} className="animate-spin" />}
                      {TOOL_LABELS[t.name] || t.name}
                    </span>
                  ))}
                </div>
              )}
              <div className={clsx("inline-block rounded-2xl px-3.5 py-2 text-left",
                m.role === "user" ? "bg-accent text-accent-ink" : "bg-surface-2 border border-line")}>
                {m.role === "user" ? (
                  <p className="text-sm whitespace-pre-wrap">{m.content}</p>
                ) : m.content ? (
                  <Markdown>{m.content}</Markdown>
                ) : (
                  <span className="inline-flex items-center gap-2 text-sm text-muted"><Loader2 size={14} className="animate-spin" /> Analysing…</span>
                )}
              </div>
              {m.error && <p className="text-xs text-critical-ink mt-1">{m.error}</p>}
              {m.sources && m.sources.length > 0 && !m.streaming && (
                <div className="flex flex-wrap items-center gap-1 mt-1.5 text-[11px] text-muted">
                  <BookOpen size={11} /> {m.sources.slice(0, 5).join(" · ")}
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
      <form className={clsx("border-t border-line flex gap-2", compact ? "p-2.5" : "p-3")}
        onSubmit={(e) => { e.preventDefault(); send(input); }}>
        <input className="input" value={input} onChange={(e) => setInput(e.target.value)} maxLength={4000}
          placeholder="e.g. Why is the compressor running hot?" aria-label="Message" />
        {busy ? (
          <button type="button" className="btn" onClick={() => abortRef.current?.abort()} aria-label="Stop"><Square size={15} /></button>
        ) : (
          <button type="submit" className="btn btn-primary" disabled={!input.trim()} aria-label="Send"><Send size={15} /></button>
        )}
      </form>
    </div>
  );
}
