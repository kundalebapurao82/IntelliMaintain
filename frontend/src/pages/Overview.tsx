import clsx from "clsx";
import {
  Activity,
  AlertTriangle,
  Cpu,
  Gauge,
  Pencil,
  Plus,
  ShieldAlert,
  Thermometer,
  Trash2,
  Waves,
  Wrench,
  Zap,
} from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { AddMachineModal, DeleteMachineModal, EditMachineModal, SensorBadges } from "../components/MachineModals";
import { ErrorNote, HealthRing, Meter, Spinner, StatTile, StatusBadge } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtNum, fmtPct, fmtRul, timeAgo } from "../lib/format";
import { useFetch, useTick } from "../lib/hooks";
import { useLive, useLiveCtx } from "../lib/live";
import type { Machine, Overview as OverviewT } from "../lib/types";
import { FAULT_LABELS } from "../lib/types";

const TYPE_LABEL: Record<string, string> = {
  induction_motor: "Induction motor",
  pump: "Pump",
  compressor: "Compressor",
  fan: "Fan",
  conveyor: "Conveyor",
};

const STATUS_RANK: Record<string, number> = { critical: 0, warning: 1, healthy: 2, unknown: 3 };

function MachineCard({
  m,
  onEdit,
  onDelete,
  canAdmin,
}: {
  m: Machine;
  onEdit: () => void;
  onDelete: () => void;
  canAdmin: boolean;
}) {
  const p = m.prediction;
  const r = m.reading;
  const device = m.devices?.[0];
  const offline = !device || device.connection !== "online";
  const blocked = device?.status === "blocked";
  const riskTone = !p ? undefined : p.failure_probability >= 0.75 ? "critical" : p.failure_probability >= 0.4 ? "warning" : "good";

  return (
    <div className="card p-4 min-w-0 relative group">
      {canAdmin && (
        <div className="absolute top-2 right-2 flex gap-1 opacity-0 group-hover:opacity-100 transition-opacity z-10">
          <button
            className="btn btn-sm"
            onClick={(e) => {
              e.preventDefault();
              onEdit();
            }}
            title="Edit machine"
          >
            <Pencil size={12} />
          </button>
          <button
            className="btn btn-sm btn-danger"
            onClick={(e) => {
              e.preventDefault();
              onDelete();
            }}
            title="Delete machine"
          >
            <Trash2 size={12} />
          </button>
        </div>
      )}
      <Link to={`/machines/${m.id}`} className="block hover:opacity-90 transition-opacity">
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-xs font-mono text-muted">{m.id}</span>
              <StatusBadge status={blocked ? "offline" : p?.status || "unknown"} />
              {m.criticality === "A" && (
                <span className="text-[10px] font-medium text-ink-2 border border-line rounded px-1">Critical asset</span>
              )}
            </div>
            <h3 className="font-medium text-ink mt-1 truncate">{m.name}</h3>
            <p className="text-xs text-muted truncate">
              {TYPE_LABEL[m.machine_type] || m.machine_type} · {m.location}
            </p>
          </div>
          <HealthRing value={p?.health_index} size={58} stroke={6} />
        </div>

        <div className="mt-3.5 space-y-2.5">
          <div>
            <div className="flex justify-between text-xs mb-1">
              <span className="text-ink-2">Failure risk (7 days)</span>
              <span className="font-medium text-ink tabular">{p ? fmtPct(p.failure_probability) : "-"}</span>
            </div>
            <Meter value={p?.failure_probability ?? 0} tone={riskTone as any} />
          </div>
          <div className="grid grid-cols-2 gap-2 text-xs">
            <div>
              <span className="text-muted block">Remaining life</span>
              <span className="text-ink font-medium">{p ? fmtRul(p.rul_hours) : "-"}</span>
            </div>
            <div className="min-w-0">
              <span className="text-muted block">Condition</span>
              <span
                className={clsx(
                  "font-medium truncate block",
                  p?.fault_type && p.fault_type !== "normal" ? "text-ink" : "text-ink-2"
                )}
              >
                {p ? FAULT_LABELS[p.fault_type] || p.fault_type : "-"}
              </span>
            </div>
          </div>
        </div>

        <div className="mt-3.5 pt-3 border-t border-line grid grid-cols-3 gap-2 text-xs">
          <div className="flex items-center gap-1.5 min-w-0" title="Vibration velocity RMS">
            <Waves size={13} className="shrink-0 text-muted" />
            <span className="tabular text-ink truncate">
              {fmtNum(r?.vibration_rms, 2)}
              <span className="text-muted"> mm/s</span>
            </span>
          </div>
          <div className="flex items-center gap-1.5 min-w-0" title="Temperature">
            <Thermometer size={13} className="shrink-0 text-muted" />
            <span className="tabular text-ink truncate">
              {fmtNum(r?.temperature, 1)}
              <span className="text-muted"> °C</span>
            </span>
          </div>
          <div className="flex items-center gap-1.5 min-w-0" title="Current">
            <Zap size={13} className="shrink-0 text-muted" />
            <span className="tabular text-ink truncate">
              {fmtNum(r?.current, 1)}
              <span className="text-muted"> A</span>
            </span>
          </div>
        </div>

        <div className="mt-2 flex items-center justify-between gap-1.5 text-[11px] text-muted">
          <div className="flex items-center gap-1.5 min-w-0">
            <span
              className={clsx(
                "w-1.5 h-1.5 rounded-full shrink-0",
                blocked ? "bg-critical" : offline ? "bg-line-strong" : "bg-good live-dot"
              )}
            />
            <span className="truncate">
              {blocked
                ? `Sensor node ${device?.id} blocked by IDS`
                : offline
                ? `Sensor node ${device?.id || "none"} offline`
                : `${device?.id} · live`}
            </span>
          </div>
          {!!m.open_alerts && (
            <span className="inline-flex items-center gap-1 text-ink-2 shrink-0">
              <AlertTriangle size={11} />
              {m.open_alerts} alert{m.open_alerts > 1 ? "s" : ""}
            </span>
          )}
        </div>

        {device && (
          <div className="mt-2 pt-2 border-t border-line/60 flex items-center justify-between gap-2">
            <span className="text-[10px] text-muted shrink-0">Sensors:</span>
            <SensorBadges types={device.sensor_types} />
          </div>
        )}
      </Link>
    </div>
  );
}

const QUESTIONS = [
  "Which machine needs attention first and why?",
  "Summarise today's security events",
  "What should we check on the air compressor?",
];

export default function Overview() {
  const live = useLive();
  const { can } = useAuth();
  const { pushToast } = useLiveCtx();
  useTick(10000);
  const { data, error, loading, reload } = useFetch<OverviewT>(
    "/api/overview",
    [live.alertVersion, live.deviceVersion, live.securityVersion],
    15000
  );
  const navigate = useNavigate();
  const [adding, setAdding] = useState(false);
  const [editingMachine, setEditingMachine] = useState<Machine | null>(null);
  const [deletingMachine, setDeletingMachine] = useState<Machine | null>(null);

  if (loading && !data) return <Spinner label="Loading plant overview…" />;
  if (!data) return <ErrorNote error={error} />;

  const machines = data.machines
    .map((m) => {
      const l = live.machines[m.id];
      const devices = m.devices?.map((d) => (live.devices[d.id] ? { ...d, connection: live.devices[d.id] } : d));
      return { ...m, devices, reading: l?.reading || m.reading, prediction: l?.prediction || m.prediction };
    })
    .sort(
      (a, b) =>
        STATUS_RANK[a.prediction?.status || "unknown"] - STATUS_RANK[b.prediction?.status || "unknown"] ||
        (a.prediction?.health_index ?? 101) - (b.prediction?.health_index ?? 101)
    );

  const k = data.kpis;
  const counts = { healthy: 0, warning: 0, critical: 0 };
  const his: number[] = [];
  let atRisk = 0;
  machines.forEach((m) => {
    const s = m.prediction?.status as keyof typeof counts;
    if (s in counts) counts[s]++;
    if (m.prediction) his.push(m.prediction.health_index);
    if ((m.prediction?.failure_probability ?? 0) >= 0.5) atRisk++;
  });
  const avg = his.length ? his.reduce((a, b) => a + b, 0) / his.length : null;

  return (
    <div>
      <div className="flex flex-wrap items-end justify-between gap-3 mb-5">
        <div>
          <h1 className="text-xl font-semibold">Plant overview</h1>
          <p className="text-sm text-ink-2 mt-0.5">
            {counts.critical > 0
              ? `${counts.critical} machine${counts.critical > 1 ? "s" : ""} in critical condition`
              : counts.warning > 0
              ? `${counts.warning} machine${counts.warning > 1 ? "s" : ""} need attention`
              : "All monitored machines are healthy"}
            {" · "}live data from {k.devices_online} of {k.devices_total} sensor nodes
          </p>
        </div>
        {can("admin") && (
          <button className="btn btn-primary" onClick={() => setAdding(true)}>
            <Plus size={15} /> Add machine
          </button>
        )}
      </div>

      <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3 mb-5">
        <StatTile
          label="Average health index"
          value={avg == null ? "-" : avg.toFixed(0)}
          sub={`${counts.healthy} healthy · ${counts.warning} warning · ${counts.critical} critical`}
          icon={<Gauge size={16} />}
          tone={avg == null ? "neutral" : avg >= 75 ? "good" : avg >= 50 ? "warning" : "critical"}
        />
        <StatTile
          label="At risk within 7 days"
          value={atRisk}
          sub="failure probability ≥ 50%"
          icon={<Activity size={16} />}
          tone={atRisk ? "critical" : "good"}
        />
        <StatTile
          label="Open alerts"
          value={k.open_alerts}
          sub={`${k.alerts_by_severity.critical || 0} critical · ${k.alerts_by_severity.warning || 0} warning`}
          icon={<AlertTriangle size={16} />}
          tone={k.alerts_by_severity.critical ? "critical" : k.open_alerts ? "warning" : "good"}
        />
        <StatTile
          label="Sensor nodes online"
          value={`${k.devices_online}/${k.devices_total}`}
          sub={k.blocked_devices ? `${k.blocked_devices} blocked by IDS` : "TLS · signed telemetry"}
          icon={<Cpu size={16} />}
          tone={k.blocked_devices || k.devices_online < k.devices_total ? "warning" : "good"}
        />
        <StatTile
          label="Security events (24 h)"
          value={k.security_events_24h}
          sub="medium severity and above"
          icon={<ShieldAlert size={16} />}
          tone={k.security_events_24h ? "warning" : "good"}
        />
        <StatTile
          label="Open work orders"
          value={k.open_work_orders}
          sub="planned maintenance"
          icon={<Wrench size={16} />}
          tone="neutral"
        />
      </div>

      <div className="grid xl:grid-cols-[1fr_22rem] gap-5">
        <div className="grid sm:grid-cols-2 2xl:grid-cols-3 gap-3 content-start">
          {machines.map((m) => (
            <MachineCard
              key={m.id}
              m={m}
              canAdmin={can("admin")}
              onEdit={() => setEditingMachine(m)}
              onDelete={() => setDeletingMachine(m)}
            />
          ))}
        </div>
        <div className="space-y-4">
          <section className="card">
            <header className="flex items-center justify-between px-4 pt-3.5 pb-2">
              <h2 className="text-sm font-semibold">Diagnostic assistant</h2>
              <button className="btn btn-sm" onClick={() => navigate("/assistant")}>
                Open assistant
              </button>
            </header>
            <div className="px-4 pb-4">
              <p className="text-xs text-ink-2">Ask questions about machines, faults, and operations.</p>
              <div className="mt-3 space-y-1.5">
                {QUESTIONS.map((q) => (
                  <button
                    key={q}
                    className="w-full text-left text-xs rounded-lg border border-line px-3 py-2 hover:bg-surface-2 transition-colors"
                    onClick={() => navigate(`/assistant?q=${encodeURIComponent(q)}`)}
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          </section>
          <section className="card p-4 text-xs text-ink-2 space-y-1.5">
            <h2 className="text-sm font-semibold text-ink mb-1">System</h2>
            <div className="flex justify-between">
              <span>MQTT broker</span>
              <span className="text-ink">{data.system.mqtt_connected ? "Connected (TLS)" : "Disconnected"}</span>
            </div>
            <div className="flex justify-between">
              <span>Messages inspected by IDS</span>
              <span className="text-ink tabular">{(data.system.ids.inspected || 0).toLocaleString()}</span>
            </div>
            <div className="flex justify-between">
              <span>Dropped by IDS</span>
              <span className="text-ink tabular">{(data.system.ids.dropped || 0).toLocaleString()}</span>
            </div>
            <div className="flex justify-between gap-2">
              <span>Model version</span>
              <span className="text-ink font-mono truncate">{data.system.model_version}</span>
            </div>
          </section>
        </div>
      </div>

      <AddMachineModal
        open={adding}
        onClose={() => setAdding(false)}
        onDone={() => {
          reload();
          pushToast({ severity: "success", title: "Machine added successfully" });
        }}
      />
      <EditMachineModal
        machine={editingMachine}
        open={!!editingMachine}
        onClose={() => setEditingMachine(null)}
        onDone={() => {
          reload();
          pushToast({ severity: "success", title: "Machine updated successfully" });
        }}
      />
      <DeleteMachineModal
        machine={deletingMachine}
        open={!!deletingMachine}
        onClose={() => setDeletingMachine(null)}
        onDeleted={() => {
          reload();
          pushToast({ severity: "success", title: `Machine ${deletingMachine?.id} deleted` });
        }}
      />
    </div>
  );
}
