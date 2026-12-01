import { ArrowLeft, Bot, ClipboardPlus, Cpu, Info, Pencil, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { FaultBars } from "../components/charts/FaultBars";
import { TimeSeriesChart, type Point } from "../components/charts/TimeSeriesChart";
import { DeleteMachineModal, EditMachineModal, SensorBadges } from "../components/MachineModals";
import { Card, ErrorNote, HealthRing, Segmented, SeverityBadge, Spinner, StatusBadge } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtNum, fmtPct, fmtRul, fmtTime, parseTs, timeAgo, titleCase } from "../lib/format";
import { useFetch } from "../lib/hooks";
import { useLive, useLiveCtx, useLiveMessages } from "../lib/live";
import type { Alert, Machine, MaintenanceRecord } from "../lib/types";
import { FAULT_LABELS } from "../lib/types";
import { WorkOrderModal } from "./Maintenance";

const ZONE_TEXT: Record<string, string> = { A: "Good", B: "Acceptable", C: "Unsatisfactory", D: "Unacceptable" };
const RANGES = [
  { value: 1, label: "1 h" },
  { value: 6, label: "6 h" },
  { value: 24, label: "24 h" },
  { value: 168, label: "7 d" },
];

interface Series { vib: Point[]; temp: Point[]; cur: Point[]; kurt: Point[] }
interface PredSeries { hi: Point[]; pf: Point[]; rul: Point[] }

export default function MachineDetail() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const { can } = useAuth();
  const live = useLive();
  const { pushToast } = useLiveCtx();
  const [hours, setHours] = useState(6);
  const [wo, setWo] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [version, setVersion] = useState(0);

  const { data: machine, error } = useFetch<Machine>(`/api/machines/${id}`, [id, live.deviceVersion, version]);
  const { data: readings } = useFetch<{ points: any[] }>(`/api/machines/${id}/readings?hours=${hours}&max_points=360`, [id, hours]);
  const { data: preds } = useFetch<{ points: any[] }>(`/api/machines/${id}/predictions?hours=${hours}&max_points=240`, [id, hours]);
  const { data: alerts } = useFetch<Alert[]>(`/api/alerts?machine_id=${id}&limit=20`, [id, live.alertVersion]);
  const { data: history } = useFetch<MaintenanceRecord[]>(`/api/maintenance?machine_id=${id}&limit=8`, [id, live.maintenanceVersion]);

  const [series, setSeries] = useState<Series>({ vib: [], temp: [], cur: [], kurt: [] });
  const [pseries, setPseries] = useState<PredSeries>({ hi: [], pf: [], rul: [] });

  useEffect(() => {
    if (!readings) return;
    const pts = readings.points.map((p) => ({ t: parseTs(p.ts)!.getTime(), p }));
    setSeries({
      vib: pts.map(({ t, p }) => ({ t, v: p.vibration_rms })),
      temp: pts.map(({ t, p }) => ({ t, v: p.temperature })),
      cur: pts.map(({ t, p }) => ({ t, v: p.current })),
      kurt: pts.map(({ t, p }) => ({ t, v: p.vibration_kurtosis })),
    });
  }, [readings]);

  useEffect(() => {
    if (!preds) return;
    const pts = preds.points.map((p) => ({ t: parseTs(p.ts)!.getTime(), p }));
    setPseries({
      hi: pts.map(({ t, p }) => ({ t, v: p.health_index })),
      pf: pts.map(({ t, p }) => ({ t, v: p.failure_probability * 100 })),
      rul: pts.map(({ t, p }) => ({ t, v: p.rul_hours })),
    });
  }, [preds]);

  // live append for short ranges
  useLiveMessages((msg) => {
    if (hours > 24 || msg.data?.machine_id !== id) return;
    const t = parseTs(msg.data.ts)?.getTime() ?? Date.now();
    const cutoff = Date.now() - hours * 3600e3;
    const push = (arr: Point[], v: number | null | undefined) =>
      [...arr.filter((p) => p.t >= cutoff), { t, v: v ?? null }].slice(-1500);
    if (msg.type === "telemetry") {
      const r = msg.data.readings;
      setSeries((s) => ({
        vib: push(s.vib, r.vibration_rms),
        temp: push(s.temp, r.temperature),
        cur: push(s.cur, r.current),
        kurt: push(s.kurt, r.vibration_kurtosis),
      }));
    } else if (msg.type === "prediction") {
      const p = msg.data;
      setPseries((s) => ({
        hi: push(s.hi, p.health_index),
        pf: push(s.pf, p.failure_probability * 100),
        rul: push(s.rul, p.rul_hours),
      }));
    }
  });

  const m = useMemo(() => {
    if (!machine) return null;
    const l = live.machines[id];
    return { ...machine, reading: l?.reading || machine.reading, prediction: l?.prediction || machine.prediction };
  }, [machine, live.machines, id]);

  if (error) return <ErrorNote error={error} />;
  if (!m) return <Spinner />;
  const p = m.prediction;
  const r = m.reading;
  const device = m.devices?.[0];
  const hasKurt = series.kurt.some((x) => x.v != null);

  return (
    <div className="space-y-4">
      <div>
        <Link to="/" className="inline-flex items-center gap-1 text-xs text-ink-2 hover:text-ink">
          <ArrowLeft size={13} /> Overview
        </Link>
        <div className="flex flex-wrap items-end justify-between gap-3 mt-2">
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h1 className="text-xl font-semibold">{m.name}</h1>
              <StatusBadge status={device?.status === "blocked" ? "offline" : p?.status || "unknown"} />
            </div>
            <p className="text-sm text-ink-2 mt-0.5">
              <span className="font-mono">{m.id}</span> · {titleCase(m.machine_type)} · {m.location} · criticality {m.criticality}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              className="btn"
              onClick={() =>
                navigate(
                  `/assistant?q=${encodeURIComponent(
                    `Diagnose ${m.id} (${m.name}): what is its condition, the likely cause and what should we do?`
                  )}`
                )
              }
            >
              <Bot size={15} /> Ask AI about this machine
            </button>
            {can("engineer") && (
              <button className="btn btn-primary" onClick={() => setWo(true)}>
                <ClipboardPlus size={15} /> Work order
              </button>
            )}
            {can("admin") && (
              <>
                <button className="btn" onClick={() => setEditOpen(true)} title="Edit machine configuration">
                  <Pencil size={15} /> Edit
                </button>
                <button className="btn btn-danger" onClick={() => setDeleteOpen(true)} title="Delete this machine">
                  <Trash2 size={15} /> Delete
                </button>
              </>
            )}
          </div>
        </div>
      </div>

      {device?.status === "blocked" && (
        <div className="rounded-lg bg-critical-soft text-critical-ink text-sm px-4 py-2.5">
          Sensor node <b>{device.id}</b> is blocked by the intrusion detection system. Live data from this machine is not trusted -
          arrange a manual inspection round and review the <Link className="underline" to="/security">security events</Link>.
        </div>
      )}

      <div className="grid lg:grid-cols-3 gap-4">
        <Card title="Health assessment" subtitle={p ? `Updated ${timeAgo(p.ts)}` : "Waiting for sensor data"}>
          <div className="flex items-center gap-5">
            <HealthRing value={p?.health_index} size={104} stroke={10} />
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 text-sm flex-1">
              <div><dt className="text-xs text-muted">Failure risk (7 d)</dt><dd className="font-semibold tabular">{p ? fmtPct(p.failure_probability) : "-"}</dd></div>
              <div><dt className="text-xs text-muted">Risk level</dt><dd className="font-semibold capitalize">{p?.risk_level || "-"}</dd></div>
              <div><dt className="text-xs text-muted">Remaining useful life</dt><dd className="font-semibold">{p ? fmtRul(p.rul_hours) : "-"}</dd></div>
              <div><dt className="text-xs text-muted">ISO 10816 zone</dt><dd className="font-semibold">{p ? `${p.iso_zone} · ${ZONE_TEXT[p.iso_zone]}` : "-"}</dd></div>
              <div><dt className="text-xs text-muted">Anomaly score</dt><dd className="font-semibold tabular">{p ? fmtNum(p.anomaly_score, 2) : "-"}</dd></div>
              <div className="min-w-0"><dt className="text-xs text-muted">Model</dt><dd className="font-mono text-xs truncate pt-0.5">{p?.model_version || "-"}</dd></div>
            </dl>
          </div>
          <p className="mt-3 text-[11px] text-muted flex gap-1">
            <Info size={12} className="shrink-0 mt-px" />
            RUL is in operating hours - a planning estimate whose uncertainty is largest early in degradation.
          </p>
        </Card>

        <Card title="Diagnosis" subtitle={p ? `Most likely: ${FAULT_LABELS[p.fault_type] || p.fault_type}` : undefined}>
          <FaultBars probs={p?.fault_probabilities} />
          {p && p.contributing_factors.length > 0 && (
            <ul className="mt-4 space-y-1.5 text-xs text-ink-2 list-disc pl-4">
              {p.contributing_factors.map((f, i) => <li key={i}>{f}</li>)}
            </ul>
          )}
        </Card>

        <Card title="Asset & sensor node">
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm">
            <div><dt className="text-xs text-muted">Rated power</dt><dd>{m.rated_power_kw} kW</dd></div>
            <div><dt className="text-xs text-muted">Rated current</dt><dd>{m.rated_current_a} A</dd></div>
            <div><dt className="text-xs text-muted">Speed</dt><dd>{m.rated_rpm} rpm</dd></div>
            <div><dt className="text-xs text-muted">ISO class</dt><dd>{m.iso_class} ({m.iso_limits.ab}/{m.iso_limits.bc}/{m.iso_limits.cd} mm/s)</dd></div>
            <div><dt className="text-xs text-muted">Temp. limits</dt><dd>{m.temp_warning_c} / {m.temp_critical_c} °C</dd></div>
            <div><dt className="text-xs text-muted">Make</dt><dd className="truncate">{m.manufacturer} {m.model_number}</dd></div>
          </dl>
          {device && (
            <div className="mt-3 pt-3 border-t border-line space-y-2">
              <div className="flex items-center gap-2 text-xs">
                <Cpu size={14} className="text-muted" />
                <span className="font-mono font-medium">{device.id}</span>
                <span className="text-muted">·</span>
                <span className={device.connection === "online" ? "text-good-ink font-medium" : "text-ink-2"}>
                  {device.status === "blocked" ? "blocked" : device.connection}
                </span>
                <span className="text-muted ml-auto">{r ? `last reading ${timeAgo(r.ts)}` : ""}</span>
              </div>
              <div className="flex items-center gap-2 pt-0.5">
                <span className="text-[11px] text-muted">Active sensors:</span>
                <SensorBadges types={device.sensor_types} />
              </div>
            </div>
          )}
          {m.notes && <p className="mt-2 text-xs text-muted">{m.notes}</p>}
        </Card>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
        <h2 className="text-base font-semibold">Sensor trends</h2>
        <Segmented options={RANGES} value={hours} onChange={setHours} />
      </div>
      <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
        <Card title="Vibration velocity RMS" subtitle={`Now ${fmtNum(r?.vibration_rms, 2)} mm/s · lines = ISO 10816 zone limits`}>
          <TimeSeriesChart id="vib" data={series.vib} color="var(--series-1)" name="Vibration" unit="mm/s"
            thresholds={[{ value: m.iso_limits.bc, label: "Zone C", tone: "warning" }, { value: m.iso_limits.cd, label: "Zone D", tone: "critical" }]} />
        </Card>
        <Card title="Temperature" subtitle={`Now ${fmtNum(r?.temperature, 1)} °C`}>
          <TimeSeriesChart id="temp" data={series.temp} color="var(--series-2)" name="Temperature" unit="°C" digits={1}
            thresholds={[{ value: m.temp_warning_c, label: "Warning", tone: "warning" }, { value: m.temp_critical_c, label: "Critical", tone: "critical" }]} />
        </Card>
        <Card title="Motor current" subtitle={`Now ${fmtNum(r?.current, 1)} A of ${m.rated_current_a} A rated`}>
          <TimeSeriesChart id="cur" data={series.cur} color="var(--series-3)" name="Current" unit="A" digits={1}
            thresholds={[{ value: m.rated_current_a, label: "Rated", tone: "warning" }, { value: m.rated_current_a * 1.25, label: "Overload", tone: "critical" }]} />
        </Card>
        <Card title="Health index" subtitle="0-100 · model + engineering rules">
          <TimeSeriesChart id="hi" data={pseries.hi} color="var(--series-1)" name="Health index" unit="" digits={0} domain={[0, 100]}
            thresholds={[{ value: 75, label: "Healthy ≥ 75", tone: "good" }, { value: 50, label: "Critical < 50", tone: "critical" }]} />
        </Card>
        <Card title="Failure probability (7 days)" subtitle="Model output, %">
          <TimeSeriesChart id="pf" data={pseries.pf} color="var(--series-7)" name="Failure probability" unit="%" digits={0} domain={[0, 100]}
            thresholds={[{ value: 50, label: "Warning", tone: "warning" }, { value: 80, label: "Critical", tone: "critical" }]} />
        </Card>
        <Card title={hasKurt ? "Vibration kurtosis" : "Remaining useful life"} subtitle={hasKurt ? "≈3 healthy · >4.5 impulsive (bearing defects)" : "Operating hours"}>
          {hasKurt ? (
            <TimeSeriesChart id="kurt" data={series.kurt} color="var(--series-4)" name="Kurtosis" unit="" digits={1}
              thresholds={[{ value: 4.5, label: "Impulsive", tone: "warning" }]} />
          ) : (
            <TimeSeriesChart id="rul" data={pseries.rul} color="var(--series-1)" name="RUL" unit="h" digits={0} />
          )}
        </Card>
      </div>
      {hasKurt && (
        <Card title="Remaining useful life estimate" subtitle="Operating hours until functional failure (capped at 1000 h)">
          <TimeSeriesChart id="rul2" data={pseries.rul} color="var(--series-1)" name="RUL" unit="h" digits={0} height={170}
            thresholds={[{ value: 168, label: "7 days", tone: "warning" }, { value: 48, label: "48 h", tone: "critical" }]} />
        </Card>
      )}

      <div className="grid lg:grid-cols-2 gap-4">
        <Card title="Alerts" action={<Link to="/alerts" className="text-xs text-accent">All alerts</Link>}>
          {!alerts?.length && <p className="text-sm text-muted">No alerts for this machine.</p>}
          <div className="divide-y divide-line -mx-4">
            {alerts?.slice(0, 8).map((a) => (
              <Link key={a.id} to={`/alerts?focus=${a.id}`} className="flex items-start gap-3 px-4 py-2.5 hover:bg-surface-2">
                <SeverityBadge severity={a.severity} />
                <div className="min-w-0 flex-1">
                  <p className="text-sm text-ink truncate">{a.title}</p>
                  <p className="text-[11px] text-muted">{fmtTime(a.created_at, true)} · {a.status}</p>
                </div>
              </Link>
            ))}
          </div>
        </Card>
        <Card title="Maintenance history" action={<Link to="/maintenance" className="text-xs text-accent">All records</Link>}>
          {!history?.length && <p className="text-sm text-muted">No maintenance records.</p>}
          <ol className="space-y-3">
            {history?.map((h) => (
              <li key={h.id} className="text-sm">
                <div className="flex items-center gap-2">
                  <span className="text-[11px] text-muted w-20 shrink-0">{fmtTime(h.created_at, true).split(",")[0]}</span>
                  <span className="text-[11px] rounded bg-surface-3 px-1.5 py-0.5 capitalize">{h.kind.replace("_", " ")}</span>
                  <span className="text-ink truncate">{h.title}</span>
                </div>
                {h.description && <p className="text-xs text-ink-2 mt-0.5 ml-22 line-clamp-2">{h.description}</p>}
              </li>
            ))}
          </ol>
        </Card>
      </div>

      <WorkOrderModal
        open={wo}
        onClose={() => setWo(false)}
        machineId={m.id}
        defaults={
          p && p.status !== "healthy"
            ? {
                title: `${FAULT_LABELS[p.fault_type] || "Inspection"} - ${m.name}`,
                description: `Symptoms: ${p.contributing_factors.join("; ")}`,
                priority: p.status === "critical" ? "urgent" : "high",
              }
            : undefined
        }
      />

      <EditMachineModal
        machine={m}
        open={editOpen}
        onClose={() => setEditOpen(false)}
        onDone={() => {
          setVersion((v) => v + 1);
          pushToast({ severity: "success", title: "Machine updated successfully" });
        }}
      />

      <DeleteMachineModal
        machine={m}
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
        onDeleted={() => {
          pushToast({ severity: "success", title: `Machine ${m.id} deleted` });
          navigate("/");
        }}
      />
    </div>
  );
}
