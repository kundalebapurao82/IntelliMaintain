import { AlertTriangle, Plus, Thermometer, Trash2, Waves, Zap } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api";
import type { Machine } from "../lib/types";
import { ErrorNote, Modal } from "./ui";

export const MACHINE_TYPES = [
  { value: "induction_motor", label: "Induction Motor" },
  { value: "pump", label: "Pump" },
  { value: "compressor", label: "Compressor" },
  { value: "fan", label: "Fan" },
  { value: "conveyor", label: "Conveyor" },
];

export const SENSOR_OPTIONS = [
  { key: "vibration", label: "Vibration", icon: Waves, color: "text-blue-500" },
  { key: "temperature", label: "Temperature", icon: Thermometer, color: "text-orange-500" },
  { key: "current", label: "Current", icon: Zap, color: "text-yellow-500" },
] as const;

export function SensorBadges({ types }: { types?: string[] }) {
  const activeTypes = types && types.length > 0 ? types : ["vibration", "temperature", "current"];
  return (
    <div className="flex flex-wrap gap-1">
      {SENSOR_OPTIONS.filter((s) => activeTypes.includes(s.key)).map((s) => (
        <span
          key={s.key}
          className="inline-flex items-center gap-1 text-[11px] rounded-full bg-surface-2 border border-line px-1.5 py-0.5 font-medium"
          title={s.label}
        >
          <s.icon size={10} className={s.color} />
          {s.label}
        </span>
      ))}
    </div>
  );
}

export interface MachineForm {
  id: string;
  name: string;
  machine_type: string;
  location: string;
  criticality: string;
  manufacturer: string;
  model_number: string;
  rated_power_kw: number;
  rated_current_a: number;
  rated_rpm: number;
  rated_voltage_v: number;
  iso_class: string;
  temp_warning_c: number;
  temp_critical_c: number;
  installed_on: string;
  notes: string;
}

export const EMPTY_FORM: MachineForm = {
  id: "",
  name: "",
  machine_type: "induction_motor",
  location: "",
  criticality: "B",
  manufacturer: "",
  model_number: "",
  rated_power_kw: 7.5,
  rated_current_a: 14.0,
  rated_rpm: 1450,
  rated_voltage_v: 415,
  iso_class: "II",
  temp_warning_c: 75,
  temp_critical_c: 90,
  installed_on: "",
  notes: "",
};

export function AddMachineModal({ open, onClose, onDone }: { open: boolean; onClose: () => void; onDone: () => void }) {
  const [form, setForm] = useState<MachineForm>({ ...EMPTY_FORM });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const f = (field: keyof MachineForm) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setForm({ ...form, [field]: e.target.value });
  const fn = (field: keyof MachineForm) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm({ ...form, [field]: parseFloat(e.target.value) || 0 });

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      await api("/api/machines", { method: "POST", json: form });
      setForm({ ...EMPTY_FORM });
      onDone();
      onClose();
    } catch (err: any) {
      setError(err.message || "Failed to create machine");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal open={open} onClose={onClose} title="Add new machine" wide>
      <form className="space-y-4" onSubmit={submit}>
        <div className="grid sm:grid-cols-2 gap-3">
          <div>
            <label className="label">Machine ID</label>
            <input className="input font-mono" required placeholder="MTR-201" value={form.id} onChange={f("id")} />
            <p className="text-[11px] text-muted mt-1">Unique identifier (e.g. MTR-101, PMP-201)</p>
          </div>
          <div>
            <label className="label">Machine name</label>
            <input className="input" required placeholder="Main drive motor" value={form.name} onChange={f("name")} />
          </div>
        </div>
        <div className="grid sm:grid-cols-3 gap-3">
          <div>
            <label className="label">Type</label>
            <select className="input" value={form.machine_type} onChange={f("machine_type")}>
              {MACHINE_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="label">Location</label>
            <input className="input" placeholder="Spinning Line 1" value={form.location} onChange={f("location")} />
          </div>
          <div>
            <label className="label">Criticality</label>
            <select className="input" value={form.criticality} onChange={f("criticality")}>
              <option value="A">A — Critical</option>
              <option value="B">B — Important</option>
              <option value="C">C — Standard</option>
            </select>
          </div>
        </div>
        <div className="grid sm:grid-cols-3 gap-3">
          <div>
            <label className="label">Manufacturer</label>
            <input className="input" placeholder="Kirloskar" value={form.manufacturer} onChange={f("manufacturer")} />
          </div>
          <div>
            <label className="label">Model number</label>
            <input className="input" placeholder="KX-160L" value={form.model_number} onChange={f("model_number")} />
          </div>
          <div>
            <label className="label">Installed on</label>
            <input className="input" type="date" value={form.installed_on} onChange={f("installed_on")} />
          </div>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div>
            <label className="label">Rated power (kW)</label>
            <input className="input" type="number" step="0.1" value={form.rated_power_kw} onChange={fn("rated_power_kw")} />
          </div>
          <div>
            <label className="label">Rated current (A)</label>
            <input className="input" type="number" step="0.1" value={form.rated_current_a} onChange={fn("rated_current_a")} />
          </div>
          <div>
            <label className="label">Rated RPM</label>
            <input className="input" type="number" value={form.rated_rpm} onChange={fn("rated_rpm")} />
          </div>
          <div>
            <label className="label">Voltage (V)</label>
            <input className="input" type="number" value={form.rated_voltage_v} onChange={fn("rated_voltage_v")} />
          </div>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div>
            <label className="label">ISO 10816 class</label>
            <select className="input" value={form.iso_class} onChange={f("iso_class")}>
              <option value="I">Class I — small machines</option>
              <option value="II">Class II — medium machines</option>
              <option value="III">Class III — large rigid</option>
              <option value="IV">Class IV — large flexible</option>
            </select>
          </div>
          <div>
            <label className="label">Temp. warning (°C)</label>
            <input className="input" type="number" value={form.temp_warning_c} onChange={fn("temp_warning_c")} />
          </div>
          <div>
            <label className="label">Temp. critical (°C)</label>
            <input className="input" type="number" value={form.temp_critical_c} onChange={fn("temp_critical_c")} />
          </div>
        </div>
        <div>
          <label className="label">Notes</label>
          <textarea className="input min-h-16" value={form.notes} onChange={f("notes")} placeholder="Bearing types, grease interval, etc." />
        </div>
        <ErrorNote error={error} />
        <div className="flex justify-end gap-2">
          <button type="button" className="btn" onClick={onClose} disabled={saving}>
            Cancel
          </button>
          <button className="btn btn-primary" disabled={saving}>
            <Plus size={15} /> {saving ? "Adding…" : "Add machine"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export function EditMachineModal({
  machine,
  open,
  onClose,
  onDone,
}: {
  machine: Machine | null;
  open: boolean;
  onClose: () => void;
  onDone: () => void;
}) {
  const [form, setForm] = useState<MachineForm>({ ...EMPTY_FORM });
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [loadedFor, setLoadedFor] = useState<string | null>(null);

  if (machine && loadedFor !== machine.id) {
    setLoadedFor(machine.id);
    setForm({
      id: machine.id,
      name: machine.name,
      machine_type: machine.machine_type,
      location: machine.location,
      criticality: machine.criticality,
      manufacturer: machine.manufacturer,
      model_number: machine.model_number,
      rated_power_kw: machine.rated_power_kw,
      rated_current_a: machine.rated_current_a,
      rated_rpm: machine.rated_rpm,
      rated_voltage_v: machine.rated_voltage_v,
      iso_class: machine.iso_class,
      temp_warning_c: machine.temp_warning_c,
      temp_critical_c: machine.temp_critical_c,
      installed_on: machine.installed_on || "",
      notes: machine.notes || "",
    });
  }

  if (!machine || !open) return null;

  const f = (field: keyof MachineForm) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    setForm({ ...form, [field]: e.target.value });
  const fn = (field: keyof MachineForm) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setForm({ ...form, [field]: parseFloat(e.target.value) || 0 });

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSaving(true);
    try {
      const { id, ...rest } = form;
      await api(`/api/machines/${machine.id}`, { method: "PUT", json: rest });
      setLoadedFor(null);
      onDone();
      onClose();
    } catch (err: any) {
      setError(err.message || "Failed to update machine");
    } finally {
      setSaving(false);
    }
  };

  const handleClose = () => {
    setLoadedFor(null);
    onClose();
  };

  return (
    <Modal open onClose={handleClose} title={`Edit machine · ${machine.id}`} wide>
      <form className="space-y-4" onSubmit={submit}>
        <div className="grid sm:grid-cols-2 gap-3">
          <div>
            <label className="label">Machine ID</label>
            <input className="input font-mono bg-surface-2" value={form.id} disabled />
            <p className="text-[11px] text-muted mt-1">ID cannot be changed after creation</p>
          </div>
          <div>
            <label className="label">Machine name</label>
            <input className="input" required value={form.name} onChange={f("name")} />
          </div>
        </div>
        <div className="grid sm:grid-cols-3 gap-3">
          <div>
            <label className="label">Type</label>
            <select className="input" value={form.machine_type} onChange={f("machine_type")}>
              {MACHINE_TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="label">Location</label>
            <input className="input" value={form.location} onChange={f("location")} />
          </div>
          <div>
            <label className="label">Criticality</label>
            <select className="input" value={form.criticality} onChange={f("criticality")}>
              <option value="A">A — Critical</option>
              <option value="B">B — Important</option>
              <option value="C">C — Standard</option>
            </select>
          </div>
        </div>
        <div className="grid sm:grid-cols-3 gap-3">
          <div>
            <label className="label">Manufacturer</label>
            <input className="input" value={form.manufacturer} onChange={f("manufacturer")} />
          </div>
          <div>
            <label className="label">Model number</label>
            <input className="input" value={form.model_number} onChange={f("model_number")} />
          </div>
          <div>
            <label className="label">Installed on</label>
            <input className="input" type="date" value={form.installed_on} onChange={f("installed_on")} />
          </div>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div>
            <label className="label">Rated power (kW)</label>
            <input className="input" type="number" step="0.1" value={form.rated_power_kw} onChange={fn("rated_power_kw")} />
          </div>
          <div>
            <label className="label">Rated current (A)</label>
            <input className="input" type="number" step="0.1" value={form.rated_current_a} onChange={fn("rated_current_a")} />
          </div>
          <div>
            <label className="label">Rated RPM</label>
            <input className="input" type="number" value={form.rated_rpm} onChange={fn("rated_rpm")} />
          </div>
          <div>
            <label className="label">Voltage (V)</label>
            <input className="input" type="number" value={form.rated_voltage_v} onChange={fn("rated_voltage_v")} />
          </div>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div>
            <label className="label">ISO 10816 class</label>
            <select className="input" value={form.iso_class} onChange={f("iso_class")}>
              <option value="I">Class I — small machines</option>
              <option value="II">Class II — medium machines</option>
              <option value="III">Class III — large rigid</option>
              <option value="IV">Class IV — large flexible</option>
            </select>
          </div>
          <div>
            <label className="label">Temp. warning (°C)</label>
            <input className="input" type="number" value={form.temp_warning_c} onChange={fn("temp_warning_c")} />
          </div>
          <div>
            <label className="label">Temp. critical (°C)</label>
            <input className="input" type="number" value={form.temp_critical_c} onChange={fn("temp_critical_c")} />
          </div>
        </div>
        <div>
          <label className="label">Notes</label>
          <textarea className="input min-h-16" value={form.notes} onChange={f("notes")} />
        </div>
        <ErrorNote error={error} />
        <div className="flex justify-end gap-2">
          <button type="button" className="btn" onClick={handleClose} disabled={saving}>
            Cancel
          </button>
          <button className="btn btn-primary" disabled={saving}>
            {saving ? "Saving…" : "Save changes"}
          </button>
        </div>
      </form>
    </Modal>
  );
}

export function DeleteMachineModal({
  machine,
  open,
  onClose,
  onDeleted,
}: {
  machine: Machine | null;
  open: boolean;
  onClose: () => void;
  onDeleted: () => void;
}) {
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!machine || !open) return null;

  const handleDelete = async () => {
    setError(null);
    setDeleting(true);
    try {
      await api(`/api/machines/${machine.id}`, { method: "DELETE" });
      onDeleted();
      onClose();
    } catch (err: any) {
      setError(err.message || "Failed to delete machine");
    } finally {
      setDeleting(false);
    }
  };

  return (
    <Modal open onClose={onClose} title={`Delete Machine · ${machine.id}`}>
      <div className="space-y-4">
        <div className="flex items-start gap-3 p-3 rounded-lg bg-critical-soft text-critical-ink">
          <AlertTriangle className="shrink-0 mt-0.5" size={20} />
          <div className="text-sm">
            <p className="font-semibold">Are you sure you want to delete {machine.name}?</p>
            <p className="mt-1 text-xs opacity-90">
              This will permanently delete this machine and cascade removal of all its historical sensor readings,
              predictions, alerts, and maintenance logs. Bound IoT sensor devices will be unassigned and available for
              re-pairing.
            </p>
          </div>
        </div>

        <p className="text-xs text-muted">
          Machine ID: <span className="font-mono text-ink font-semibold">{machine.id}</span>
          <br />
          Location: <span className="text-ink font-medium">{machine.location || "N/A"}</span>
        </p>

        <ErrorNote error={error} />

        <div className="flex justify-end gap-2 pt-2">
          <button type="button" className="btn" onClick={onClose} disabled={deleting}>
            Cancel
          </button>
          <button type="button" className="btn btn-danger" onClick={handleDelete} disabled={deleting}>
            <Trash2 size={14} />
            {deleting ? "Deleting…" : "Permanently delete"}
          </button>
        </div>
      </div>
    </Modal>
  );
}
