import clsx from "clsx";
import { Check, CheckCheck, ChevronDown, Loader2, Siren, Sparkles } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Markdown } from "../components/Markdown";
import { Card, EmptyState, ErrorNote, PageHeader, Segmented, SeverityBadge, Spinner } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtTime, timeAgo } from "../lib/format";
import { useFetch, useTick } from "../lib/hooks";
import { markAlertsRead, useLive } from "../lib/live";
import type { Alert } from "../lib/types";

const CATEGORY_LABEL: Record<string, string> = {
  condition: "Condition", prediction: "Prediction", security: "Security", connectivity: "Connectivity",
};

function AlertRow({ a, expanded, onToggle, onChanged }: { a: Alert; expanded: boolean; onToggle: () => void; onChanged: () => void }) {
  const { can } = useAuth();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const act = async (kind: "acknowledge" | "resolve" | "analyze") => {
    setBusy(kind);
    try {
      await api(`/api/alerts/${a.id}/${kind}`, { method: "POST", json: kind === "resolve" ? { note } : {} });
      onChanged();
    } finally {
      setBusy(null);
    }
  };
  return (
    <div id={`alert-${a.id}`} className={clsx("border-b border-line last:border-0", a.status === "resolved" && "opacity-75")}>
      <button className="w-full text-left px-4 py-3 flex items-start gap-3 hover:bg-surface-2" onClick={onToggle} aria-expanded={expanded}>
        <div className="w-20 shrink-0 pt-0.5"><SeverityBadge severity={a.severity} /></div>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-ink">{a.title}</p>
          <p className="text-xs text-muted mt-0.5">
            {CATEGORY_LABEL[a.category]} · {a.machine_id || a.device_id} · raised {timeAgo(a.created_at)}
            {a.occurrences > 1 ? ` · seen ${a.occurrences}×` : ""} · <span className="capitalize">{a.status}</span>
            {a.acknowledged_by ? ` by ${a.acknowledged_by}` : ""}
          </p>
        </div>
        {a.ai_summary && <Sparkles size={14} className="text-accent shrink-0 mt-1" aria-label="AI analysis available" />}
        <ChevronDown size={16} className={clsx("shrink-0 mt-1 text-muted transition-transform", expanded && "rotate-180")} />
      </button>
      {expanded && (
        <div className="px-4 pb-4 sm:pl-27 space-y-3">
          <p className="text-sm text-ink-2">{a.message}</p>
          <div className="text-xs text-muted flex flex-wrap gap-x-4 gap-y-1">
            <span>Created {fmtTime(a.created_at, true)}</span>
            <span>Updated {fmtTime(a.updated_at, true)}</span>
            {a.resolved_at && <span>Resolved {fmtTime(a.resolved_at, true)}</span>}
            {a.machine_id && <Link className="text-accent" to={`/machines/${a.machine_id}`}>Open machine</Link>}
            {a.category === "security" && <Link className="text-accent" to="/security">Security console</Link>}
          </div>
          {a.ai_summary ? (
            <div className="rounded-xl border border-line bg-surface-2 p-3.5">
              <p className="text-xs font-medium text-accent flex items-center gap-1.5 mb-1"><Sparkles size={13} /> AI incident analysis</p>
              <Markdown>{a.ai_summary}</Markdown>
            </div>
          ) : a.status !== "resolved" && can("engineer") && (
            <button className="btn btn-sm" onClick={() => act("analyze")} disabled={!!busy}>
              {busy === "analyze" ? <Loader2 size={13} className="animate-spin" /> : <Sparkles size={13} />} Generate AI analysis
            </button>
          )}
          {a.resolution_note && <p className="text-xs text-ink-2"><b>Resolution:</b> {a.resolution_note}</p>}
          {a.status !== "resolved" && can("engineer") && (
            <div className="flex flex-wrap gap-2 items-center">
              {a.status === "open" && (
                <button className="btn btn-sm" onClick={() => act("acknowledge")} disabled={!!busy}><Check size={13} /> Acknowledge</button>
              )}
              <input className="input max-w-xs py-1 text-xs" placeholder="Resolution note (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
              <button className="btn btn-sm btn-primary" onClick={() => act("resolve")} disabled={!!busy}><CheckCheck size={13} /> Resolve</button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function Alerts() {
  const live = useLive();
  useTick(15000);
  const [params] = useSearchParams();
  const focus = Number(params.get("focus")) || null;
  const [status, setStatus] = useState<"active" | "resolved" | "">("active");
  const [category, setCategory] = useState("");
  const [severity, setSeverity] = useState("");
  const [expanded, setExpanded] = useState<number | null>(focus);
  const q = new URLSearchParams({ limit: "300" });
  if (status) q.set("status", status);
  if (category) q.set("category", category);
  if (severity) q.set("severity", severity);
  const { data, error, loading, reload } = useFetch<Alert[]>(`/api/alerts?${q}`, [status, category, severity, live.alertVersion]);

  useEffect(() => markAlertsRead(), [live.alertVersion]);
  useEffect(() => {
    if (focus && data) document.getElementById(`alert-${focus}`)?.scrollIntoView({ block: "center" });
  }, [focus, data]);

  const counts = { critical: 0, warning: 0, info: 0 };
  data?.forEach((a) => { counts[a.severity]++; });

  return (
    <div>
      <PageHeader title="Alerts & notifications"
        subtitle="Condition, prediction, security and connectivity alerts. Critical alerts receive an automatic AI incident analysis."
        actions={<Segmented options={[{ value: "active", label: "Active" }, { value: "resolved", label: "Resolved" }, { value: "", label: "All" }]}
          value={status} onChange={setStatus} />} />
      <div className="flex flex-wrap gap-2 mb-3">
        <select className="input w-auto py-1.5" value={category} onChange={(e) => setCategory(e.target.value)} aria-label="Category">
          <option value="">All categories</option>
          {Object.entries(CATEGORY_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <select className="input w-auto py-1.5" value={severity} onChange={(e) => setSeverity(e.target.value)} aria-label="Severity">
          <option value="">All severities</option>
          <option value="critical">Critical</option>
          <option value="warning">Warning</option>
          <option value="info">Info</option>
        </select>
        {data && <span className="text-xs text-muted self-center ml-1">{data.length} alerts · {counts.critical} critical · {counts.warning} warning · {counts.info} info</span>}
      </div>
      <ErrorNote error={error} />
      {loading && !data ? <Spinner /> : (
        <Card className="overflow-hidden" >
          <div className="-m-4">
            {!data?.length && <EmptyState icon={<Siren size={28} />} title="No alerts match these filters" />}
            {data?.map((a) => (
              <AlertRow key={a.id} a={a} expanded={expanded === a.id} onChanged={reload}
                onToggle={() => setExpanded(expanded === a.id ? null : a.id)} />
            ))}
          </div>
        </Card>
      )}
    </div>
  );
}
