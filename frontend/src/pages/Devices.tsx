import clsx from "clsx";
import { Copy, Cpu, Download, KeyRound, Link2, Lock, Plus, Radio, Thermometer, Unlock, Waves, Zap } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { Card, EmptyState, ErrorNote, Modal, PageHeader, Spinner } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtNum, timeAgo } from "../lib/format";
import { useFetch, useTick } from "../lib/hooks";
import { useLive, useLiveCtx } from "../lib/live";
import type { Device, Machine } from "../lib/types";

interface Provision {
  device: Device;
  credentials: { username: string; password: string; hmac_key: string };
  mqtt: { host: string; port: number; tls: boolean; topic: string };
  esp32_config_h: string;
  raspberry_pi_env: string;
  ca_cert: string;
  warning: string;
}

const SENSOR_OPTIONS = [
  { key: "vibration", label: "Vibration", icon: Waves, color: "text-blue-500" },
  { key: "temperature", label: "Temperature", icon: Thermometer, color: "text-orange-500" },
  { key: "current", label: "Current", icon: Zap, color: "text-yellow-500" },
] as const;

function SensorBadges({ types }: { types: string[] }) {
  return (
    <div className="flex flex-wrap gap-1">
      {SENSOR_OPTIONS.filter((s) => types.includes(s.key)).map((s) => (
        <span key={s.key} className="inline-flex items-center gap-1 text-[11px] rounded-full bg-surface-2 border border-line px-1.5 py-0.5"
          title={s.label}>
          <s.icon size={10} className={s.color} />{s.label}
        </span>
      ))}
    </div>
  );
}

function CopyBlock({ label, text, filename }: { label: string; text: string; filename?: string }) {
  const { pushToast } = useLiveCtx();
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      pushToast({ severity: "success", title: `${label} copied` });
    } catch {
      pushToast({ severity: "warning", title: "Clipboard not available - select and copy manually" });
    }
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "file.txt";
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div>
      <div className="flex items-center justify-between mb-1">
        <span className="label mb-0">{label}</span>
        <div className="flex gap-1">
          <button type="button" className="btn btn-sm" onClick={copy}><Copy size={12} /> Copy</button>
          {filename && <button type="button" className="btn btn-sm" onClick={download}><Download size={12} /> {filename}</button>}
        </div>
      </div>
      <pre className="text-[11px] font-mono bg-surface-2 border border-line rounded-lg p-2.5 max-h-44 overflow-auto whitespace-pre-wrap break-all">{text}</pre>
    </div>
  );
}

function ProvisionResult({ p, onClose }: { p: Provision | null; onClose: () => void }) {
  if (!p) return null;
  return (
    <Modal open onClose={onClose} title={`Provisioning bundle · ${p.device.id}`} wide>
      <div className="space-y-3">
        <div className="rounded-lg bg-warning-soft text-warning-ink text-sm px-3 py-2">{p.warning} Rotating credentials disconnects the device until it is re-flashed.</div>
        <div className="grid sm:grid-cols-3 gap-3 text-sm">
          <div><span className="label">MQTT username</span><span className="font-mono">{p.credentials.username}</span></div>
          <div><span className="label">Broker</span><span className="font-mono">{p.mqtt.host}:{p.mqtt.port} (TLS)</span></div>
          <div className="min-w-0"><span className="label">Telemetry topic</span><span className="font-mono text-xs break-all">{p.mqtt.topic}</span></div>
        </div>
        <CopyBlock label="ESP32 firmware config (hardware/esp32_firmware/IntelliMaintainNode/config.h)" text={p.esp32_config_h} filename="config.h" />
        <CopyBlock label="Raspberry Pi gateway settings (hardware/raspberry_pi_gateway/gateway.env)" text={p.raspberry_pi_env} filename="gateway.env" />
        <CopyBlock label="Broker CA certificate" text={p.ca_cert} filename="ca.crt" />
      </div>
    </Modal>
  );
}

function RegisterModal({ open, onClose, machines, onDone }: { open: boolean; onClose: () => void; machines: Machine[]; onDone: (p: Provision) => void }) {
  const [form, setForm] = useState({ id: "", kind: "esp32", machine_id: "", description: "", require_signature: true,
    sensor_types: ["vibration", "temperature", "current"] as string[] });
  const [error, setError] = useState<string | null>(null);
  const toggleSensor = (key: string) => {
    setForm((f) => {
      const has = f.sensor_types.includes(key);
      const next = has ? f.sensor_types.filter((s) => s !== key) : [...f.sensor_types, key];
      return { ...f, sensor_types: next };
    });
  };
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (form.sensor_types.length === 0) { setError("Select at least one sensor type"); return; }
    try {
      const res = await api<Provision>("/api/devices", { method: "POST", json: form });
      setForm({ id: "", kind: "esp32", machine_id: "", description: "", require_signature: true,
        sensor_types: ["vibration", "temperature", "current"] });
      onDone(res);
      onClose();
    } catch (err: any) {
      setError(err.message);
    }
  };
  return (
    <Modal open={open} onClose={onClose} title="Register a sensor node">
      <form className="space-y-3" onSubmit={submit}>
        <div className="grid sm:grid-cols-2 gap-3">
          <div>
            <label className="label">Device ID (MQTT username)</label>
            <input className="input font-mono" required pattern="[A-Za-z0-9_.\-]{3,64}" placeholder="esp32-motor-07" value={form.id}
              onChange={(e) => setForm({ ...form, id: e.target.value })} />
          </div>
          <div>
            <label className="label">Hardware</label>
            <select className="input" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
              <option value="esp32">ESP32 node</option>
              <option value="rpi">Raspberry Pi gateway</option>
            </select>
          </div>
        </div>
        <div>
          <label className="label">Monitored machine (can be bound later)</label>
          <select className="input" value={form.machine_id} onChange={(e) => setForm({ ...form, machine_id: e.target.value })}>
            <option value="">Not assigned yet (bench testing)</option>
            {machines.map((m) => <option key={m.id} value={m.id}>{m.id} · {m.name}</option>)}
          </select>
        </div>
        <div>
          <label className="label">Attached sensors</label>
          <p className="text-[11px] text-muted mb-2">Select which physical sensors are connected to this device</p>
          <div className="flex flex-wrap gap-2">
            {SENSOR_OPTIONS.map((s) => {
              const checked = form.sensor_types.includes(s.key);
              return (
                <label key={s.key}
                  className={clsx("flex items-center gap-2 rounded-lg border px-3 py-2 cursor-pointer transition-colors text-sm",
                    checked ? "border-accent bg-accent-soft text-ink" : "border-line bg-surface hover:bg-surface-2 text-ink-2")}>
                  <input type="checkbox" className="sr-only" checked={checked} onChange={() => toggleSensor(s.key)} />
                  <s.icon size={15} className={checked ? s.color : "text-muted"} />
                  {s.label}
                </label>
              );
            })}
          </div>
        </div>
        <div>
          <label className="label">Description / mounting position</label>
          <input className="input" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} placeholder="ADXL345 on DE bearing housing" />
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={form.require_signature} onChange={(e) => setForm({ ...form, require_signature: e.target.checked })} />
          Require HMAC-signed telemetry (recommended)
        </label>
        <ErrorNote error={error} />
        <div className="flex justify-end gap-2">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button className="btn btn-primary"><KeyRound size={15} /> Create &amp; generate credentials</button>
        </div>
      </form>
    </Modal>
  );
}

function EditModal({ device, machines, onClose, onDone }: { device: Device | null; machines: Machine[]; onClose: () => void; onDone: () => void }) {
  const [machineId, setMachineId] = useState("");
  const [sig, setSig] = useState(true);
  const [status, setStatus] = useState("active");
  const [cal, setCal] = useState("{}");
  const [sensorTypes, setSensorTypes] = useState<string[]>(["vibration", "temperature", "current"]);
  const [error, setError] = useState<string | null>(null);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  if (device && loadedFor !== device.id) {
    setLoadedFor(device.id);
    setMachineId(device.machine_id || "");
    setSig(device.require_signature);
    setStatus(device.status === "disabled" ? "disabled" : "active");
    setCal(JSON.stringify(device.calibration || {}, null, 2));
    setSensorTypes(device.sensor_types || ["vibration", "temperature", "current"]);
  }
  if (!device) return null;
  const toggleSensor = (key: string) => {
    setSensorTypes((prev) => prev.includes(key) ? prev.filter((s) => s !== key) : [...prev, key]);
  };
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (sensorTypes.length === 0) { setError("Select at least one sensor type"); return; }
    try {
      const calibration = JSON.parse(cal || "{}");
      await api(`/api/devices/${device.id}`, {
        method: "PUT",
        json: { machine_id: machineId || null, require_signature: sig, calibration, sensor_types: sensorTypes,
          ...(device.status !== "blocked" ? { status } : {}) },
      });
      onDone();
      onClose();
    } catch (err: any) {
      setError(err instanceof SyntaxError ? "Calibration must be valid JSON" : err.message);
    }
  };
  return (
    <Modal open onClose={() => { setLoadedFor(null); onClose(); }} title={`Configure ${device.id}`}>
      <form className="space-y-3" onSubmit={submit}>
        <div>
          <label className="label">Bound machine</label>
          <select className="input" value={machineId} onChange={(e) => setMachineId(e.target.value)}>
            <option value="">Not assigned</option>
            {machines.map((m) => <option key={m.id} value={m.id}>{m.id} · {m.name}</option>)}
          </select>
        </div>
        {device.status !== "blocked" && (
          <div>
            <label className="label">State</label>
            <select className="input" value={status} onChange={(e) => setStatus(e.target.value)}>
              <option value="active">Active</option>
              <option value="disabled">Disabled (refuse connections)</option>
            </select>
          </div>
        )}
        <div>
          <label className="label">Attached sensors</label>
          <div className="flex flex-wrap gap-2">
            {SENSOR_OPTIONS.map((s) => {
              const checked = sensorTypes.includes(s.key);
              return (
                <label key={s.key}
                  className={clsx("flex items-center gap-2 rounded-lg border px-3 py-2 cursor-pointer transition-colors text-sm",
                    checked ? "border-accent bg-accent-soft text-ink" : "border-line bg-surface hover:bg-surface-2 text-ink-2")}>
                  <input type="checkbox" className="sr-only" checked={checked} onChange={() => toggleSensor(s.key)} />
                  <s.icon size={15} className={checked ? s.color : "text-muted"} />
                  {s.label}
                </label>
              );
            })}
          </div>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={sig} onChange={(e) => setSig(e.target.checked)} /> Require HMAC signatures
        </label>
        <div>
          <label className="label">Per-signal calibration (value × scale + offset)</label>
          <textarea className="input font-mono text-xs min-h-24" value={cal} onChange={(e) => setCal(e.target.value)}
            placeholder='{"temperature": {"scale": 1.0, "offset": -1.5}}' />
        </div>
        <ErrorNote error={error} />
        <div className="flex justify-between gap-2">
          <button type="button" className="btn btn-danger" onClick={async () => {
            if (!confirm(`Delete ${device.id}? Its credentials stop working immediately.`)) return;
            await api(`/api/devices/${device.id}`, { method: "DELETE" });
            setLoadedFor(null); onDone(); onClose();
          }}>Delete node</button>
          <div className="flex gap-2">
            <button type="button" className="btn" onClick={() => { setLoadedFor(null); onClose(); }}>Cancel</button>
            <button className="btn btn-primary">Save</button>
          </div>
        </div>
      </form>
    </Modal>
  );
}

export default function Devices() {
  const { can } = useAuth();
  const live = useLive();
  useTick(5000);
  const { data, error, loading, reload } = useFetch<Device[]>("/api/devices", [live.deviceVersion, live.securityVersion], 10000);
  const { data: machines } = useFetch<Machine[]>("/api/machines", []);
  const { data: unassigned } = useFetch<any[]>("/api/devices/unassigned/live", [], 4000);
  const [registering, setRegistering] = useState(false);
  const [provision, setProvision] = useState<Provision | null>(null);
  const [editing, setEditing] = useState<Device | null>(null);
  const { pushToast } = useLiveCtx();

  const action = async (d: Device, kind: "block" | "unblock" | "rotate") => {
    if (kind === "rotate") {
      if (!confirm(`Rotate credentials for ${d.id}? The node disconnects until it is re-flashed with the new config.`)) return;
      setProvision(await api<Provision>(`/api/devices/${d.id}/rotate-credentials`, { method: "POST" }));
    } else {
      if (kind === "block" && !confirm(`Block ${d.id}? Its machine will no longer be monitored.`)) return;
      await api(`/api/devices/${d.id}/${kind}`, { method: "POST", json: {} });
    }
    reload();
  };
  const identify = async (d: Device) => {
    try {
      await api(`/api/devices/${d.id}/command`, { method: "POST", json: { cmd: "identify" } });
      pushToast({ severity: "success", title: `Identify command sent to ${d.id}` });
    } catch (e: any) {
      pushToast({ severity: "warning", title: e.message });
    }
  };

  return (
    <div className="space-y-4">
      <PageHeader title="Devices" subtitle="Edge sensor nodes (ESP32 / Raspberry Pi), provisioning, calibration and trust status"
        actions={can("admin") && <button className="btn btn-primary" onClick={() => setRegistering(true)}><Plus size={15} /> Register node</button>} />
      <ErrorNote error={error} />

      {!!unassigned?.length && (
        <Card title="Unassigned nodes streaming data" subtitle="Bench-test view: authenticated telemetry from nodes not yet bound to a machine">
          <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-3">
            {unassigned.map((u) => (
              <div key={u.device_id} className="rounded-lg border border-line p-3">
                <div className="flex items-center gap-2">
                  <Radio size={14} className="text-good-ink live-dot" />
                  <span className="font-mono text-sm">{u.device_id}</span>
                  <span className="text-[11px] text-muted ml-auto">seq {u.seq} · {timeAgo(u.ts)}</span>
                </div>
                <div className="grid grid-cols-3 gap-2 mt-2 text-xs">
                  <div><span className="text-muted block">Vibration</span>{fmtNum(u.readings.vibration_rms, 2)} mm/s</div>
                  <div><span className="text-muted block">Temp.</span>{fmtNum(u.readings.temperature, 1)} °C</div>
                  <div><span className="text-muted block">Current</span>{fmtNum(u.readings.current, 2)} A</div>
                </div>
                {can("admin") && data && (
                  <button className="btn btn-sm mt-2" onClick={() => setEditing(data.find((d) => d.id === u.device_id) || null)}><Link2 size={12} /> Bind to machine</button>
                )}
              </div>
            ))}
          </div>
        </Card>
      )}

      {loading && !data ? <Spinner /> : !data?.length ? (
        <Card><EmptyState icon={<Cpu size={28} />} title="No devices registered" /></Card>
      ) : (
        <div className="card overflow-x-auto">
          <table className="w-full text-sm min-w-[900px]">
            <thead>
              <tr className="text-left text-xs text-muted border-b border-line">
                <th className="font-medium px-4 py-2.5">Node</th>
                <th className="font-medium px-2 py-2.5">Machine</th>
                <th className="font-medium px-2 py-2.5">Sensors</th>
                <th className="font-medium px-2 py-2.5">Status</th>
                <th className="font-medium px-2 py-2.5">Last seen</th>
                <th className="font-medium px-2 py-2.5 text-right">Messages</th>
                <th className="font-medium px-2 py-2.5">Security</th>
                <th className="font-medium px-4 py-2.5 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {data.map((d) => {
                const conn = live.devices[d.id] || d.connection;
                return (
                  <tr key={d.id} className="align-top">
                    <td className="px-4 py-3">
                      <p className="font-mono text-ink">{d.id}</p>
                      <p className="text-[11px] text-muted">{d.kind === "simulator" ? "Virtual ESP32 (simulator)" : d.kind.toUpperCase()}{d.fw_version ? ` · fw ${d.fw_version}` : ""}{d.rssi ? ` · ${d.rssi} dBm` : ""}</p>
                    </td>
                    <td className="px-2 py-3">{d.machine_id ? <Link className="font-mono text-xs text-accent" to={`/machines/${d.machine_id}`}>{d.machine_id}</Link> : <span className="text-xs text-muted">unassigned</span>}</td>
                    <td className="px-2 py-3">
                      <SensorBadges types={d.sensor_types || ["vibration", "temperature", "current"]} />
                    </td>
                    <td className="px-2 py-3">
                      {d.status === "blocked" ? (
                        <span className="inline-flex items-center gap-1 text-xs font-medium text-critical-ink"><Lock size={12} /> Blocked</span>
                      ) : d.status === "disabled" ? (
                        <span className="text-xs text-ink-2">Disabled</span>
                      ) : (
                        <span className={clsx("inline-flex items-center gap-1.5 text-xs", conn === "online" ? "text-good-ink" : "text-ink-2")}>
                          <span className={clsx("w-1.5 h-1.5 rounded-full", conn === "online" ? "bg-good live-dot" : "bg-line-strong")} />
                          {conn === "online" ? "Online" : "Offline"}
                        </span>
                      )}
                      {d.blocked_reason && <p className="text-[11px] text-muted max-w-48">{d.blocked_reason}</p>}
                    </td>
                    <td className="px-2 py-3 text-xs text-ink-2 whitespace-nowrap">{timeAgo(d.last_seen)}</td>
                    <td className="px-2 py-3 text-xs text-right tabular">{d.messages_total.toLocaleString()}</td>
                    <td className="px-2 py-3 text-xs text-ink-2">TLS · {d.require_signature ? "HMAC signed" : "unsigned"}</td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex flex-wrap justify-end gap-1.5">
                        {can("engineer") && d.kind !== "simulator" && <button className="btn btn-sm" onClick={() => identify(d)}>Identify</button>}
                        {can("admin") && <>
                          <button className="btn btn-sm" onClick={() => setEditing(d)}>Configure</button>
                          <button className="btn btn-sm" onClick={() => action(d, "rotate")} title="Rotate credentials"><KeyRound size={12} /></button>
                          {d.status === "blocked"
                            ? <button className="btn btn-sm" onClick={() => action(d, "unblock")}><Unlock size={12} /> Unblock</button>
                            : <button className="btn btn-sm btn-danger" onClick={() => action(d, "block")}><Lock size={12} /> Block</button>}
                        </>}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <Card title="Connecting real hardware" subtitle="The software fleet and physical nodes use the same contract - no backend changes needed">
        <ol className="list-decimal pl-5 space-y-1.5 text-sm text-ink-2">
          <li>Register the node above and download its <code className="font-mono text-xs">config.h</code> (ESP32) or <code className="font-mono text-xs">gateway.env</code> (Raspberry Pi).</li>
          <li>Flash <code className="font-mono text-xs">hardware/esp32_firmware</code> or run <code className="font-mono text-xs">hardware/raspberry_pi_gateway/gateway.py</code> - it publishes signed JSON to <code className="font-mono text-xs">intellimaintain/v1/&lt;device_id&gt;/telemetry</code> over TLS port 8883.</li>
          <li>Verify readings in "Unassigned nodes streaming data", apply calibration, then bind the node to its machine (and disable the virtual node for that machine).</li>
          <li>Security events for the node appear on the Security page; predictions start after 10 readings.</li>
        </ol>
      </Card>

      <RegisterModal open={registering} onClose={() => setRegistering(false)} machines={machines || []} onDone={(p) => { setProvision(p); reload(); }} />
      <ProvisionResult p={provision} onClose={() => setProvision(null)} />
      <EditModal device={editing} machines={machines || []} onClose={() => setEditing(null)} onDone={reload} />
    </div>
  );
}
