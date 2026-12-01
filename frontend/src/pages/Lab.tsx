import clsx from "clsx";
import { FlaskConical, Power, PowerOff, ShieldAlert, Wrench, Zap } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Card, ErrorNote, PageHeader, Spinner } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtPct, fmtRul } from "../lib/format";
import { useFetch } from "../lib/hooks";
import { useLive, useLiveCtx } from "../lib/live";
import { FAULT_LABELS, type Machine } from "../lib/types";

const ATTACKS: Record<string, { label: string; detail: string }> = {
  flood: { label: "Message flooding (DoS)", detail: "Compromised node publishes ~40 msg/s" },
  replay: { label: "Replay attack", detail: "Captured messages are re-sent" },
  injection: { label: "False data injection", detail: "Signed but physically impossible values" },
  tampering: { label: "Man-in-the-middle tampering", detail: "Values changed in transit (signature breaks)" },
  spoofing: { label: "Device spoofing", detail: "Node impersonates another device / topic" },
  brute_force: { label: "Password brute force", detail: "Repeated wrong MQTT logins" },
  topic_scan: { label: "Topic scanning", detail: "Wildcard subscription to sniff all data" },
  malformed: { label: "Protocol fuzzing", detail: "Malformed / oversized payloads" },
};

export default function Lab() {
  const { can } = useAuth();
  const live = useLive();
  const { pushToast } = useLiveCtx();
  const { data, error } = useFetch<{ state: any; attack_scenarios: string[]; faults: string[] }>("/api/simulator/state", []);
  const { data: machineList } = useFetch<Machine[]>("/api/machines", [], 20000);
  const [fault, setFault] = useState<Record<string, string>>({});
  const [minutes, setMinutes] = useState(6);
  const [target, setTarget] = useState("CNV-501");

  const sim = live.simState || data?.state;
  const send = async (body: Record<string, unknown>, msg: string) => {
    try {
      await api("/api/simulator/command", { method: "POST", json: body });
      pushToast({ severity: "info", title: msg });
    } catch (e: any) {
      pushToast({ severity: "warning", title: e.message });
    }
  };

  if (error) return <ErrorNote error={error} />;
  if (!data) return <Spinner />;
  const machines: any[] = sim?.machines || [];

  return (
    <div className="space-y-4">
      <PageHeader title="Simulation lab"
        subtitle="Virtual ESP32 fleet for development, demos and validation before physical sensors are installed" />

      <div className="rounded-lg border border-line bg-surface px-4 py-3 text-sm text-ink-2 flex gap-2">
        <FlaskConical size={16} className="shrink-0 mt-0.5 text-accent" />
        <p>Each virtual node speaks the exact MQTT/TLS contract of the real firmware. Degradation is time-accelerated
          ({sim ? `${Math.round(sim.time_scale)}×` : "…"}: one real second = {sim ? Math.round(sim.time_scale / 60) : "…"} simulated minutes), so a fault that develops over weeks unfolds in minutes.
          Because the simulator knows the hidden true condition, predictions can be checked against ground truth - impossible on a real plant.</p>
      </div>

      <Card title="Model predictions vs. ground truth" subtitle="Live - true values come from the physics simulator, predictions from the ML service"
        action={can("engineer") && (
          <div className="flex items-center gap-2 text-xs">
            <label htmlFor="mins" className="text-ink-2">Injected fault fails in</label>
            <select id="mins" className="input py-1 w-auto text-xs" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
              {[3, 6, 10, 20].map((m) => <option key={m} value={m}>{m} min</option>)}
            </select>
          </div>
        )}>
        <div className="-mx-4 overflow-x-auto">
          <table className="w-full text-sm min-w-[980px]">
            <thead>
              <tr className="text-left text-xs text-muted border-b border-line">
                <th className="font-medium px-4 py-2">Machine</th>
                <th className="font-medium px-2 py-2">True condition</th>
                <th className="font-medium px-2 py-2">Predicted condition</th>
                <th className="font-medium px-2 py-2 text-right">True health</th>
                <th className="font-medium px-2 py-2 text-right">True RUL</th>
                <th className="font-medium px-2 py-2 text-right">Predicted RUL</th>
                <th className="font-medium px-2 py-2 text-right">Failure risk</th>
                <th className="font-medium px-4 py-2 text-right">Controls</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {machines.map((m) => {
                const p = live.machines[m.machine_id]?.prediction || machineList?.find((x) => x.id === m.machine_id)?.prediction;
                const match = p && (p.fault_type === m.fault || (m.fault !== "normal" && m.health > 0.8 && p.fault_type === "normal"));
                return (
                  <tr key={m.machine_id} className="align-middle">
                    <td className="px-4 py-2.5">
                      <Link to={`/machines/${m.machine_id}`} className="font-mono text-accent text-xs">{m.machine_id}</Link>
                      <p className="text-[11px] text-muted">{m.device_id} · {m.powered ? (m.connected ? "publishing" : "connecting") : "powered off"}</p>
                    </td>
                    <td className="px-2 py-2.5">{FAULT_LABELS[m.fault]}{m.failed && <span className="ml-1 text-xs text-critical-ink">(failed)</span>}</td>
                    <td className="px-2 py-2.5">
                      {p ? <span className={clsx(match ? "text-ink" : "text-serious-ink")}>{FAULT_LABELS[p.fault_type]}</span> : <span className="text-muted">-</span>}
                      {p && <span className="text-[11px] text-muted"> {fmtPct(p.fault_confidence)}</span>}
                    </td>
                    <td className="px-2 py-2.5 text-right tabular">{(m.health * 100).toFixed(0)}%</td>
                    <td className="px-2 py-2.5 text-right tabular">{fmtRul(m.rul_hours)}</td>
                    <td className="px-2 py-2.5 text-right tabular">{p ? fmtRul(p.rul_hours) : "-"}</td>
                    <td className="px-2 py-2.5 text-right tabular">{p ? fmtPct(p.failure_probability) : "-"}</td>
                    <td className="px-4 py-2.5">
                      {can("engineer") ? (
                        <div className="flex justify-end gap-1.5">
                          <select className="input py-1 text-xs w-36" value={fault[m.machine_id] || ""} aria-label="Fault to inject"
                            onChange={(e) => setFault({ ...fault, [m.machine_id]: e.target.value })}>
                            <option value="">Inject fault…</option>
                            {data.faults.map((f) => <option key={f} value={f}>{FAULT_LABELS[f]}</option>)}
                          </select>
                          <button className="btn btn-sm" disabled={!fault[m.machine_id]} title="Inject"
                            onClick={() => send({ action: "inject_fault", machine_id: m.machine_id, fault: fault[m.machine_id], minutes_to_failure: minutes },
                              `${FAULT_LABELS[fault[m.machine_id]]} injected into ${m.machine_id}`)}><Zap size={12} /></button>
                          <button className="btn btn-sm" title="Repair" onClick={() => send({ action: "repair", machine_id: m.machine_id }, `${m.machine_id} repaired`)}><Wrench size={12} /></button>
                          {m.powered
                            ? <button className="btn btn-sm" title="Power off node (tests offline alerts)" onClick={() => send({ action: "power_off", machine_id: m.machine_id }, `${m.device_id} powered off`)}><PowerOff size={12} /></button>
                            : <button className="btn btn-sm" title="Power on node" onClick={() => send({ action: "power_on", machine_id: m.machine_id }, `${m.device_id} powered on`)}><Power size={12} /></button>}
                        </div>
                      ) : <span className="text-xs text-muted">engineer role required</span>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!machines.length && <p className="px-4 py-4 text-sm text-muted">Simulator not running. Start it with <code className="font-mono">python run.py start</code>.</p>}
        </div>
        {can("engineer") && sim && (
          <div className="flex flex-wrap items-center gap-2 mt-3 text-xs text-ink-2">
            <span>Time acceleration:</span>
            {[60, 300, 900, 3600].map((v) => (
              <button key={v} className={clsx("btn btn-sm", Math.round(sim.time_scale) === v && "btn-primary")}
                onClick={() => send({ action: "set_time_scale", value: v }, `Time scale set to ${v}×`)}>{v}×</button>
            ))}
          </div>
        )}
      </Card>

      <Card title={<span className="inline-flex items-center gap-1.5"><ShieldAlert size={15} /> Cyber-attack scenarios</span>}
        subtitle="Validate the security layer. Results appear on the Security page within seconds; repeated attacks auto-block the targeted node."
        action={can("admin") && (
          <select className="input py-1 text-xs w-auto" value={target} onChange={(e) => setTarget(e.target.value)} aria-label="Target machine">
            {machines.map((m) => <option key={m.machine_id} value={m.machine_id}>target: {m.machine_id} ({m.device_id})</option>)}
          </select>
        )}>
        {!can("admin") ? <p className="text-sm text-muted">Admin role required to launch attack simulations.</p> : (
          <div className="grid sm:grid-cols-2 xl:grid-cols-4 gap-2.5">
            {data.attack_scenarios.map((s) => (
              <button key={s} className="text-left rounded-lg border border-line p-3 hover:bg-surface-2 hover:border-line-strong"
                onClick={() => send({ action: "attack", scenario: s, machine_id: target }, `Attack '${ATTACKS[s]?.label || s}' launched against ${target}`)}>
                <p className="text-sm font-medium text-ink">{ATTACKS[s]?.label || s}</p>
                <p className="text-xs text-muted mt-0.5">{ATTACKS[s]?.detail}</p>
              </button>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
