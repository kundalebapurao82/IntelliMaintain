import clsx from "clsx";
import { CheckCircle2, ClipboardList, Plus } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Card, EmptyState, ErrorNote, Modal, PageHeader, Segmented, Spinner } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtTime } from "../lib/format";
import { useFetch } from "../lib/hooks";
import { useLive, useLiveCtx } from "../lib/live";
import type { Machine, MaintenanceRecord } from "../lib/types";
import { FAULT_LABELS } from "../lib/types";

const PRIORITY_CLS: Record<string, string> = {
  urgent: "bg-critical-soft text-critical-ink",
  high: "bg-serious-soft text-serious-ink",
  medium: "bg-warning-soft text-warning-ink",
  low: "bg-surface-3 text-ink-2",
};

export function WorkOrderModal({ open, onClose, machineId, defaults, onCreated }: {
  open: boolean; onClose: () => void; machineId?: string;
  defaults?: { title?: string; description?: string; priority?: string }; onCreated?: () => void;
}) {
  const { data: machines } = useFetch<Machine[]>(open ? "/api/machines" : null, [open]);
  const { pushToast } = useLiveCtx();
  const [form, setForm] = useState({ machine_id: machineId || "", kind: "work_order", title: "", description: "", priority: "medium" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (open) setForm({ machine_id: machineId || "", kind: "work_order", title: defaults?.title || "", description: defaults?.description || "", priority: defaults?.priority || "medium" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api("/api/maintenance", { method: "POST", json: form });
      pushToast({ severity: "success", title: form.kind === "work_order" ? "Work order created" : "Maintenance record saved", body: form.title });
      onCreated?.();
      onClose();
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={open} onClose={onClose} title="New maintenance entry">
      <form className="space-y-3" onSubmit={submit}>
        <div className="grid sm:grid-cols-2 gap-3">
          <div>
            <label className="label">Machine</label>
            <select className="input" required value={form.machine_id} onChange={(e) => setForm({ ...form, machine_id: e.target.value })}>
              <option value="">Select…</option>
              {machines?.map((m) => <option key={m.id} value={m.id}>{m.id} · {m.name}</option>)}
            </select>
          </div>
          <div>
            <label className="label">Type</label>
            <select className="input" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              <option value="work_order">Work order (planned)</option>
              <option value="inspection">Inspection (done)</option>
              <option value="lubrication">Lubrication (done)</option>
              <option value="repair">Repair (done)</option>
              <option value="replacement">Replacement (done)</option>
              <option value="calibration">Alignment / calibration (done)</option>
            </select>
          </div>
        </div>
        <div>
          <label className="label">Title</label>
          <input className="input" required maxLength={160} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
        </div>
        <div>
          <label className="label">Description (symptoms, actions, parts, safety)</label>
          <textarea className="input min-h-28" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </div>
        <div>
          <label className="label">Priority</label>
          <select className="input" value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}>
            {["low", "medium", "high", "urgent"].map((p) => <option key={p}>{p}</option>)}
          </select>
        </div>
        <ErrorNote error={error} />
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        </div>
      </form>
    </Modal>
  );
}

function CloseModal({ record, onClose, onDone }: { record: MaintenanceRecord | null; onClose: () => void; onDone: () => void }) {
  const [fault, setFault] = useState("");
  const [parts, setParts] = useState("");
  const [downtime, setDowntime] = useState("0");
  const [notes, setNotes] = useState("");
  const [reset, setReset] = useState(true);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setFault(""); setParts(""); setDowntime("0"); setNotes(record?.description || "");
  }, [record]);
  if (!record) return null;
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    await api(`/api/maintenance/${record.id}`, {
      method: "PUT",
      json: { status: "done", fault_type: fault, parts_used: parts, downtime_hours: Number(downtime) || 0, description: notes, reset_simulation: reset },
    });
    setBusy(false);
    onDone();
    onClose();
  };
  return (
    <Modal open={!!record} onClose={onClose} title={`Complete work order #${record.id}`}>
      <form className="space-y-3" onSubmit={submit}>
        <p className="text-sm text-ink-2">{record.machine_id} · {record.title}</p>
        <div>
          <label className="label">Confirmed root cause (used to retrain the models on real plant data)</label>
          <select className="input" value={fault} onChange={(e) => setFault(e.target.value)}>
            <option value="">Not determined / no fault</option>
            {Object.entries(FAULT_LABELS).filter(([k]) => k !== "normal").map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div><label className="label">Parts used</label><input className="input" value={parts} onChange={(e) => setParts(e.target.value)} /></div>
          <div><label className="label">Downtime (h)</label><input className="input" type="number" min="0" step="0.5" value={downtime} onChange={(e) => setDowntime(e.target.value)} /></div>
        </div>
        <div><label className="label">Work performed</label><textarea className="input min-h-24" value={notes} onChange={(e) => setNotes(e.target.value)} /></div>
        <label className="flex items-center gap-2 text-xs text-ink-2">
          <input type="checkbox" checked={reset} onChange={(e) => setReset(e.target.checked)} />
          Machine is simulated: reset its condition to healthy after repair
        </label>
        <div className="flex justify-end gap-2">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary" disabled={busy}><CheckCircle2 size={15} /> Mark complete</button>
        </div>
      </form>
    </Modal>
  );
}

export default function Maintenance() {
  const { can } = useAuth();
  const live = useLive();
  const [filter, setFilter] = useState<"active" | "all">("active");
  const [creating, setCreating] = useState(false);
  const [closing, setClosing] = useState<MaintenanceRecord | null>(null);
  const { data, error, loading, reload } = useFetch<MaintenanceRecord[]>(
    `/api/maintenance?limit=300${filter === "active" ? "&kind=work_order&status=active" : ""}`, [filter, live.maintenanceVersion]);

  const setStatus = async (r: MaintenanceRecord, status: string) => {
    await api(`/api/maintenance/${r.id}`, { method: "PUT", json: { status } });
    reload();
  };

  return (
    <div>
      <PageHeader title="Maintenance" subtitle="Work orders and maintenance history - indexed into the AI assistant's knowledge base"
        actions={<>
          <Segmented options={[{ value: "active", label: "Open work orders" }, { value: "all", label: "Full history" }]} value={filter} onChange={setFilter} />
          {can("engineer") && <button className="btn btn-primary" onClick={() => setCreating(true)}><Plus size={15} /> New entry</button>}
        </>} />
      <ErrorNote error={error} />
      {loading && !data ? <Spinner /> : !data?.length ? (
        <Card><EmptyState icon={<ClipboardList size={28} />} title={filter === "active" ? "No open work orders" : "No maintenance records"}>
          Work orders can be created here, from a machine page, or by asking the AI assistant.
        </EmptyState></Card>
      ) : (
        <div className="card overflow-x-auto">
          <table className="w-full text-sm min-w-[760px]">
            <thead>
              <tr className="text-left text-xs text-muted border-b border-line">
                <th className="font-medium px-4 py-2.5">Date</th>
                <th className="font-medium px-2 py-2.5">Machine</th>
                <th className="font-medium px-2 py-2.5">Entry</th>
                <th className="font-medium px-2 py-2.5">Priority</th>
                <th className="font-medium px-2 py-2.5">Status</th>
                <th className="font-medium px-4 py-2.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {data.map((r) => (
                <tr key={r.id} className="align-top">
                  <td className="px-4 py-3 text-xs text-ink-2 whitespace-nowrap tabular">{fmtTime(r.created_at, true)}</td>
                  <td className="px-2 py-3"><Link className="font-mono text-xs text-accent" to={`/machines/${r.machine_id}`}>{r.machine_id}</Link></td>
                  <td className="px-2 py-3 max-w-md">
                    <div className="flex items-center gap-2">
                      <span className="text-[11px] rounded bg-surface-3 px-1.5 py-0.5 capitalize shrink-0">{r.kind.replace("_", " ")}</span>
                      <span className="font-medium text-ink">{r.title}</span>
                    </div>
                    {r.description && <p className="text-xs text-ink-2 mt-1 line-clamp-3">{r.description}</p>}
                    <p className="text-[11px] text-muted mt-1">
                      by {r.author}{r.parts_used ? ` · parts: ${r.parts_used}` : ""}{r.downtime_hours ? ` · ${r.downtime_hours} h downtime` : ""}
                      {r.fault_type ? ` · root cause: ${FAULT_LABELS[r.fault_type] || r.fault_type}` : ""}
                    </p>
                  </td>
                  <td className="px-2 py-3"><span className={clsx("text-[11px] rounded-full px-2 py-0.5 capitalize", PRIORITY_CLS[r.priority])}>{r.priority}</span></td>
                  <td className="px-2 py-3 text-xs capitalize whitespace-nowrap">{r.status.replace("_", " ")}</td>
                  <td className="px-4 py-3 text-right whitespace-nowrap">
                    {can("engineer") && r.kind === "work_order" && r.status !== "done" && (
                      <div className="inline-flex gap-1.5">
                        {r.status === "open" && <button className="btn btn-sm" onClick={() => setStatus(r, "in_progress")}>Start</button>}
                        <button className="btn btn-sm" onClick={() => setClosing(r)}>Complete</button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <WorkOrderModal open={creating} onClose={() => setCreating(false)} onCreated={reload} />
      <CloseModal record={closing} onClose={() => setClosing(null)} onDone={reload} />
    </div>
  );
}
