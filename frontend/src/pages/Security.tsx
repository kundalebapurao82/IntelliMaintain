import clsx from "clsx";
import { CheckCircle2, CircleX, FlaskConical, Lock, ShieldAlert, ShieldCheck, Unlock } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Card, EmptyState, ErrorNote, PageHeader, Segmented, SeverityBadge, Spinner, StatTile } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtTime, parseTs, titleCase } from "../lib/format";
import { useFetch, useTick } from "../lib/hooks";
import { useLive } from "../lib/live";
import type { SecurityEvent } from "../lib/types";

interface Summary {
  hours: number;
  by_type: { event_type: string; severity: string; source: string; count: number }[];
  timeline: { ts: string; low: number; medium: number; high: number; critical: number }[];
  bucket_minutes: number;
  blocked_devices: { id: string; machine_id: string | null; reason: string }[];
  ids_stats: Record<string, number>;
  ids_ml_loaded: boolean;
  broker: Record<string, any>;
  pipeline: Record<string, number>;
  controls: Record<string, any>;
  ml_metrics: { random_forest: { accuracy: number; macro_f1: number }; isolation_forest: { detection_rate: number; false_positive_rate: number } } | null;
}

const SEV_COLORS = [
  { key: "low", label: "Low", color: "var(--muted)" },
  { key: "medium", label: "Medium", color: "var(--warning)" },
  { key: "high", label: "High", color: "var(--serious)" },
  { key: "critical", label: "Critical", color: "var(--critical)" },
];

function Control({ ok, label, detail }: { ok: boolean; label: string; detail?: string }) {
  return (
    <li className="flex items-start gap-2.5 py-1.5">
      {ok ? <CheckCircle2 size={16} className="text-good-ink shrink-0 mt-0.5" aria-label="enabled" /> : <CircleX size={16} className="text-critical-ink shrink-0 mt-0.5" aria-label="disabled" />}
      <div className="min-w-0">
        <p className="text-sm text-ink">{label}</p>
        {detail && <p className="text-xs text-muted">{detail}</p>}
      </div>
    </li>
  );
}

export default function Security() {
  const live = useLive();
  const { can } = useAuth();
  useTick(20000);
  const [hours, setHours] = useState(24);
  const [sev, setSev] = useState("");
  const { data: s, error, reload } = useFetch<Summary>(`/api/security/summary?hours=${hours}`, [hours, live.securityVersion, live.deviceVersion], 15000);
  const { data: events } = useFetch<SecurityEvent[]>(`/api/security/events?hours=${hours}&limit=200${sev ? `&severity=${sev}` : ""}`, [hours, sev, live.securityVersion]);

  const unblock = async (id: string) => {
    await api(`/api/devices/${id}/unblock`, { method: "POST" });
    reload();
  };

  if (!s) return error ? <ErrorNote error={error} /> : <Spinner />;
  const inspected = s.ids_stats.inspected || 0;
  const dropped = s.ids_stats.dropped || 0;
  const typeRows = Object.values(s.by_type.reduce<Record<string, { event_type: string; count: number; severity: string; sources: Set<string> }>>((acc, r) => {
    const cur = acc[r.event_type] || { event_type: r.event_type, count: 0, severity: r.severity, sources: new Set() };
    cur.count += r.count;
    cur.sources.add(r.source);
    const rank = ["low", "medium", "high", "critical"];
    if (rank.indexOf(r.severity) > rank.indexOf(cur.severity)) cur.severity = r.severity;
    acc[r.event_type] = cur;
    return acc;
  }, {})).sort((a, b) => b.count - a.count);
  const total = typeRows.reduce((a, r) => a + r.count, 0);
  const timeline = s.timeline.map((t) => ({ ...t, t: parseTs(t.ts)!.getTime() }));
  const c = s.controls;

  return (
    <div className="space-y-4">
      <PageHeader title="Security & intrusion detection"
        subtitle="TLS MQTT broker, device authentication, topic ACLs, signed telemetry and a two-layer IDS (rules + machine learning)"
        actions={<>
          <Segmented options={[{ value: 1, label: "1 h" }, { value: 24, label: "24 h" }, { value: 168, label: "7 d" }]} value={hours} onChange={setHours} />
          {can("admin") && <Link to="/lab" className="btn"><FlaskConical size={15} /> Attack simulation</Link>}
        </>} />

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <StatTile label="Messages inspected by IDS" value={inspected.toLocaleString()} sub="since API start" icon={<ShieldCheck size={16} />} tone="good" />
        <StatTile label="Messages dropped" value={dropped.toLocaleString()} sub={inspected ? `${((dropped / inspected) * 100).toFixed(1)}% of traffic` : "-"}
          icon={<ShieldAlert size={16} />} tone={dropped ? "warning" : "good"} />
        <StatTile label={`Security events (${hours === 1 ? "1 h" : hours === 24 ? "24 h" : "7 d"})`} value={total}
          sub={`${typeRows.filter((r) => r.severity === "critical").reduce((a, r) => a + r.count, 0)} critical`}
          icon={<ShieldAlert size={16} />} tone={total ? "warning" : "good"} />
        <StatTile label="Blocked devices" value={s.blocked_devices.length} sub={`${s.broker.clients_connected ?? "-"} broker clients · ${s.broker.auth_failures ?? 0} auth failures`}
          icon={<Lock size={16} />} tone={s.blocked_devices.length ? "critical" : "good"} />
      </div>

      {s.blocked_devices.length > 0 && (
        <Card title="Quarantined sensor nodes" subtitle="Machines behind these nodes are not monitored until the node is verified and unblocked">
          <div className="divide-y divide-line -mx-4">
            {s.blocked_devices.map((d) => (
              <div key={d.id} className="flex flex-wrap items-center gap-3 px-4 py-2.5">
                <Lock size={15} className="text-critical-ink" />
                <span className="font-mono text-sm">{d.id}</span>
                {d.machine_id && <Link to={`/machines/${d.machine_id}`} className="text-xs text-accent">{d.machine_id}</Link>}
                <span className="text-xs text-ink-2 flex-1 min-w-40">{d.reason}</span>
                {can("admin") && <button className="btn btn-sm" onClick={() => unblock(d.id)}><Unlock size={13} /> Unblock</button>}
              </div>
            ))}
          </div>
        </Card>
      )}

      <div className="grid lg:grid-cols-[1fr_22rem] gap-4">
        <Card title="Security events over time" subtitle={`Events per ${s.bucket_minutes} minutes, by severity`}>
          {timeline.length === 0 ? (
            <EmptyState icon={<ShieldCheck size={26} />} title="No security events in this period">All telemetry passed authentication, ACL and IDS checks.</EmptyState>
          ) : (
            <>
            <div className="flex flex-wrap gap-x-4 gap-y-1 mb-2 text-xs text-ink-2" aria-label="Legend">
              {SEV_COLORS.map((c) => (
                <span key={c.key} className="inline-flex items-center gap-1.5"><span className="w-2.5 h-2.5 rounded-sm" style={{ background: c.color }} />{c.label}</span>
              ))}
            </div>
            <div className="h-56">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={timeline} margin={{ top: 8, right: 8, left: -18, bottom: 0 }} barCategoryGap={2}>
                  <CartesianGrid vertical={false} stroke="var(--grid)" />
                  <XAxis dataKey="t" type="category" tickFormatter={(t) => new Date(t).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}
                    tick={{ fill: "var(--axis)", fontSize: 11 }} tickLine={false} axisLine={{ stroke: "var(--line-strong)" }} minTickGap={30} />
                  <YAxis allowDecimals={false} tick={{ fill: "var(--axis)", fontSize: 11 }} tickLine={false} axisLine={false} />
                  <Tooltip cursor={{ fill: "var(--surface-2)" }} content={({ active, payload, label }) => active && payload?.length ? (
                    <div className="card px-3 py-2 text-xs shadow-lg space-y-0.5">
                      <div className="text-muted">{new Date(label as number).toLocaleString(undefined, { hour: "2-digit", minute: "2-digit", day: "2-digit", month: "short" })}</div>
                      {payload.filter((p) => Number(p.value) > 0).reverse().map((p) => (
                        <div key={p.dataKey as string} className="flex items-center gap-1.5">
                          <span className="w-2 h-2 rounded-sm" style={{ background: p.color }} />
                          <span className="text-ink-2 capitalize">{p.dataKey as string}</span>
                          <span className="ml-auto pl-3 font-semibold text-ink tabular">{p.value as number}</span>
                        </div>
                      ))}
                    </div>) : null} />
                  {SEV_COLORS.map((c, i) => (
                    <Bar key={c.key} dataKey={c.key} name={c.label} stackId="s" fill={c.color} maxBarSize={24}
                      stroke="var(--surface)" strokeWidth={1} radius={i === SEV_COLORS.length - 1 ? [4, 4, 0, 0] : 0} isAnimationActive={false} />
                  ))}
                </BarChart>
              </ResponsiveContainer>
            </div>
            </>
          )}
        </Card>

        <Card title="Security controls">
          <ul className="-my-1.5">
            <Control ok={!!c.tls} label="TLS 1.2+ encrypted MQTT" detail={c.plaintext_listener ? "Warning: plaintext listener enabled" : "Plaintext listener disabled"} />
            <Control ok label="Per-device authentication + topic ACLs" detail="bcrypt credentials, publish only to own topics" />
            <Control ok={c.signed_devices === c.devices_total} label="HMAC-SHA256 signed telemetry" detail={`${c.signed_devices}/${c.devices_total} devices require signatures`} />
            <Control ok label="Replay & freshness protection" detail={`Sequence numbers, ±${c.max_clock_skew_s} s timestamp window`} />
            <Control ok label="Rate limiting" detail={`${c.max_msgs_per_sec} msg/s per device (token bucket)`} />
            <Control ok={!!c.auto_block} label="Automatic quarantine" detail={`${c.auto_block_threshold} high-severity detections within 2 min`} />
            <Control ok={s.ids_ml_loaded} label="ML intrusion detection"
              detail={s.ml_metrics ? `RandomForest F1 ${s.ml_metrics.random_forest.macro_f1} · IsolationForest detection ${(s.ml_metrics.isolation_forest.detection_rate * 100).toFixed(0)}%` : "model not loaded"} />
          </ul>
        </Card>
      </div>

      <div className="grid lg:grid-cols-[22rem_1fr] gap-4">
        <Card title="Detections by type">
          {typeRows.length === 0 ? <p className="text-sm text-muted">None.</p> : (
            <table className="w-full text-sm">
              <tbody className="divide-y divide-line">
                {typeRows.map((r) => (
                  <tr key={r.event_type}>
                    <td className="py-2 pr-2">
                      <p className="text-ink">{titleCase(r.event_type)}</p>
                      <p className="text-[11px] text-muted">{[...r.sources].join(", ")}</p>
                    </td>
                    <td className="py-2 px-2"><SeverityBadge severity={r.severity} /></td>
                    <td className="py-2 pl-2 text-right tabular font-medium">{r.count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
        <Card title="Event log" action={
          <select className="input py-1 text-xs w-auto" value={sev} onChange={(e) => setSev(e.target.value)} aria-label="Severity filter">
            <option value="">All severities</option>
            {SEV_COLORS.map((x) => <option key={x.key} value={x.key}>{x.label}</option>)}
          </select>}>
          <div className="-mx-4 overflow-x-auto max-h-[28rem] overflow-y-auto">
            <table className="w-full text-sm min-w-[640px]">
              <thead className="sticky top-0 bg-surface">
                <tr className="text-left text-xs text-muted border-b border-line">
                  <th className="font-medium px-4 py-2">Time</th>
                  <th className="font-medium px-2 py-2">Severity</th>
                  <th className="font-medium px-2 py-2">Event</th>
                  <th className="font-medium px-2 py-2">Source</th>
                  <th className="font-medium px-4 py-2">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {events?.map((e) => (
                  <tr key={e.id} className="align-top">
                    <td className="px-4 py-2 text-xs text-ink-2 whitespace-nowrap tabular">{fmtTime(e.ts, true)}</td>
                    <td className="px-2 py-2"><SeverityBadge severity={e.severity} /></td>
                    <td className="px-2 py-2">
                      <p className="text-ink">{e.description}</p>
                      <p className="text-[11px] text-muted font-mono">{e.event_type}{e.device_id ? ` · ${e.device_id}` : ""}{e.source_ip ? ` · ${e.source_ip}` : ""}</p>
                    </td>
                    <td className="px-2 py-2 text-xs text-ink-2">{e.source}</td>
                    <td className={clsx("px-4 py-2 text-xs whitespace-nowrap", e.action_taken !== "logged" ? "text-ink" : "text-muted")}>{e.action_taken}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {!events?.length && <p className="text-sm text-muted px-4 py-4">No events.</p>}
          </div>
        </Card>
      </div>
    </div>
  );
}
