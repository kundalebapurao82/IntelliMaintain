export type Role = "admin" | "engineer" | "viewer";
export type Status = "healthy" | "warning" | "critical" | "unknown";

export interface User {
  id: number;
  username: string;
  full_name: string;
  email: string;
  role: Role;
}

export interface Reading {
  ts: string;
  vibration_rms: number;
  temperature: number;
  current: number;
  vibration_peak?: number | null;
  vibration_kurtosis?: number | null;
  crest_factor?: number | null;
  ambient_temperature?: number | null;
  voltage?: number | null;
  rpm?: number | null;
}

export interface Prediction {
  ts: string;
  machine_id: string;
  health_index: number;
  status: Status;
  failure_probability: number;
  risk_level: "low" | "medium" | "high" | "critical";
  rul_hours: number;
  fault_type: string;
  fault_confidence: number;
  fault_probabilities: Record<string, number>;
  anomaly_score: number;
  iso_zone: string;
  model_version: string;
  contributing_factors: string[];
}

export interface DeviceRef {
  id: string;
  kind: string;
  status: string;
  connection: string;
  last_seen: string | null;
}

export interface Machine {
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
  iso_limits: { ab: number; bc: number; cd: number };
  reading?: Reading | null;
  prediction?: Prediction | null;
  devices?: DeviceRef[];
  monitored?: boolean;
  open_alerts?: number;
}

export interface Alert {
  id: number;
  created_at: string;
  updated_at: string;
  machine_id: string | null;
  device_id: string | null;
  severity: "info" | "warning" | "critical";
  category: "condition" | "prediction" | "security" | "connectivity";
  rule: string;
  title: string;
  message: string;
  status: "open" | "acknowledged" | "resolved";
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  resolved_at: string | null;
  resolution_note: string;
  ai_summary: string;
  occurrences: number;
  data: Record<string, unknown>;
}

export interface SecurityEvent {
  id: number;
  ts: string;
  source: string;
  event_type: string;
  severity: "low" | "medium" | "high" | "critical";
  device_id: string | null;
  client_id?: string | null;
  source_ip?: string | null;
  description: string;
  action_taken: string;
  details: Record<string, unknown>;
}

export interface Device {
  id: string;
  machine_id: string | null;
  kind: string;
  description: string;
  require_signature: boolean;
  status: "active" | "blocked" | "disabled";
  blocked_reason: string;
  connection: string;
  last_seen: string | null;
  last_seq: number;
  fw_version: string;
  ip_address: string;
  rssi: number | null;
  messages_total: number;
  messages_rejected: number;
  calibration: Record<string, { scale?: number; offset?: number }>;
  sensor_types: string[];
  topics: { telemetry: string; status: string; command: string };
}

export interface MaintenanceRecord {
  id: number;
  created_at: string;
  machine_id: string;
  kind: string;
  title: string;
  description: string;
  priority: "low" | "medium" | "high" | "urgent";
  status: "open" | "in_progress" | "done";
  author: string;
  parts_used: string;
  downtime_hours: number;
  fault_type: string;
  completed_at: string | null;
}

export interface Overview {
  plant: string;
  kpis: {
    machines: number;
    healthy: number;
    warning: number;
    critical: number;
    avg_health: number | null;
    open_alerts: number;
    alerts_by_severity: Record<string, number>;
    security_events_24h: number;
    blocked_devices: number;
    devices_online: number;
    devices_total: number;
    open_work_orders: number;
    at_risk_7d: number;
  };
  machines: Machine[];
  recent_alerts: Pick<Alert, "id" | "severity" | "category" | "title" | "machine_id" | "device_id" | "status" | "created_at">[];
  system: {
    mqtt_connected: boolean;
    ids: Record<string, number>;
    model_version: string;
    agent: string;
    llm_provider: string;
  };
}

export interface ChatEvent {
  type: "session" | "token" | "tool_start" | "tool_end" | "sources" | "done" | "error";
  session_id?: string;
  provider?: string;
  model?: string;
  content?: string;
  name?: string;
  args?: unknown;
  preview?: string;
  sources?: string[];
  message?: string;
}

export const FAULT_LABELS: Record<string, string> = {
  normal: "Normal operation",
  bearing_wear: "Bearing wear",
  imbalance_misalignment: "Imbalance / misalignment",
  overheating: "Overheating / cooling",
  electrical_fault: "Electrical fault",
};
