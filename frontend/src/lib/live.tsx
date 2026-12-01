/**
 * Real-time data layer: one WebSocket per tab, fanned out to components.
 * High-frequency telemetry goes through a subscribe() emitter (charts append points
 * without re-rendering the app); aggregate state is published at most ~3x per second.
 */
import { createContext, useContext, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { getToken } from "./api";
import type { Alert, Prediction, Reading, SecurityEvent } from "./types";

type Listener = (msg: LiveMessage) => void;
export interface LiveMessage {
  type: string;
  ts: number;
  data: any;
}

export interface Toast {
  id: number;
  severity: "info" | "warning" | "critical" | "success";
  title: string;
  body?: string;
  link?: string;
}

interface Snapshot {
  connected: boolean;
  mqttConnected: boolean | null;
  machines: Record<string, { reading?: Reading; prediction?: Prediction }>;
  devices: Record<string, string>; // device -> online/offline
  alertVersion: number;
  securityVersion: number;
  deviceVersion: number;
  maintenanceVersion: number;
  lastSecurityEvent: SecurityEvent | null;
  simState: any;
  unread: number;
}

class LiveStore {
  snap: Snapshot = {
    connected: false,
    mqttConnected: null,
    machines: {},
    devices: {},
    alertVersion: 0,
    securityVersion: 0,
    deviceVersion: 0,
    maintenanceVersion: 0,
    lastSecurityEvent: null,
    simState: null,
    unread: 0,
  };
  private draft: Snapshot = this.snap;
  private subs = new Set<() => void>();
  private listeners = new Set<Listener>();
  private timer: number | null = null;

  subscribe = (fn: () => void) => {
    this.subs.add(fn);
    return () => {
      this.subs.delete(fn);
    };
  };
  getSnapshot = () => this.snap;
  onMessage(fn: Listener) {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  }
  update(fn: (d: Snapshot) => Snapshot, immediate = false) {
    this.draft = fn(this.draft);
    if (immediate) return this.flush();
    if (this.timer === null) this.timer = window.setTimeout(() => this.flush(), 350);
  }
  flush() {
    if (this.timer !== null) window.clearTimeout(this.timer);
    this.timer = null;
    this.snap = this.draft;
    this.subs.forEach((s) => s());
  }
  emit(msg: LiveMessage) {
    this.listeners.forEach((l) => l(msg));
  }
}

export const liveStore = new LiveStore();

interface LiveCtx {
  toasts: Toast[];
  pushToast: (t: Omit<Toast, "id">) => void;
  dismissToast: (id: number) => void;
  desktopNotify: boolean;
  setDesktopNotify: (v: boolean) => void;
}
const Ctx = createContext<LiveCtx>(null as unknown as LiveCtx);

export function LiveProvider({ children, enabled }: { children: ReactNode; enabled: boolean }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [desktopNotify, setDesktopNotifyState] = useState<boolean>(() => {
    try {
      return localStorage.getItem("im_desktop_notify") === "1";
    } catch {
      return false;
    }
  });
  const toastId = useRef(1);
  const notifyRef = useRef(desktopNotify);
  notifyRef.current = desktopNotify;

  const pushToast = (t: Omit<Toast, "id">) => {
    const id = toastId.current++;
    setToasts((prev) => [...prev.slice(-4), { ...t, id }]);
    window.setTimeout(() => setToasts((prev) => prev.filter((x) => x.id !== id)), t.severity === "critical" ? 12000 : 6000);
  };
  const dismissToast = (id: number) => setToasts((prev) => prev.filter((x) => x.id !== id));

  const setDesktopNotify = async (v: boolean) => {
    if (v && "Notification" in window && Notification.permission !== "granted") {
      const perm = await Notification.requestPermission();
      if (perm !== "granted") v = false;
    }
    setDesktopNotifyState(v);
    try {
      localStorage.setItem("im_desktop_notify", v ? "1" : "0");
    } catch {
      /* ignore */
    }
  };

  useEffect(() => {
    if (!enabled) return;
    let ws: WebSocket | null = null;
    let retry = 0;
    let closed = false;
    let reconnectTimer: number | undefined;

    const handle = (msg: LiveMessage) => {
      liveStore.emit(msg);
      const d = msg.data;
      switch (msg.type) {
        case "hello":
        case "system":
          liveStore.update((s) => ({ ...s, mqttConnected: d.mqtt_connected }), true);
          break;
        case "telemetry":
          liveStore.update((s) => ({
            ...s,
            machines: { ...s.machines, [d.machine_id]: { ...s.machines[d.machine_id], reading: { ts: d.ts, ...d.readings } } },
          }));
          break;
        case "prediction":
          liveStore.update((s) => ({
            ...s,
            machines: { ...s.machines, [d.machine_id]: { ...s.machines[d.machine_id], prediction: d } },
          }));
          break;
        case "alert_created":
        case "alert_updated": {
          const a = d as Alert;
          liveStore.update((s) => ({
            ...s,
            alertVersion: s.alertVersion + 1,
            unread: msg.type === "alert_created" && a.severity !== "info" ? s.unread + 1 : s.unread,
          }), true);
          const important = a.status !== "resolved" && a.severity !== "info";
          if (msg.type === "alert_created" && important) {
            pushToast({ severity: a.severity === "critical" ? "critical" : "warning", title: a.title, body: a.message, link: "/alerts" });
            if (notifyRef.current && "Notification" in window && Notification.permission === "granted") {
              new Notification(`IntelliMaintain: ${a.title}`, { body: a.message.slice(0, 180), tag: `alert-${a.id}` });
            }
          } else if (msg.type === "alert_updated" && a.ai_summary && a.status !== "resolved" && a.severity === "critical") {
            // AI incident report arrived
          }
          break;
        }
        case "security_event":
          liveStore.update((s) => ({ ...s, securityVersion: s.securityVersion + 1, lastSecurityEvent: d }));
          break;
        case "device_status":
          liveStore.update((s) => ({ ...s, devices: { ...s.devices, [d.device_id]: d.connection }, deviceVersion: s.deviceVersion + 1 }));
          break;
        case "device_updated":
          liveStore.update((s) => ({ ...s, deviceVersion: s.deviceVersion + 1 }), true);
          if (d.status === "blocked") pushToast({ severity: "critical", title: `Device ${d.device_id} blocked`, body: d.reason, link: "/devices" });
          break;
        case "work_order_created":
          liveStore.update((s) => ({ ...s, maintenanceVersion: s.maintenanceVersion + 1 }), true);
          pushToast({ severity: "info", title: `Work order created for ${d.machine_id}`, body: d.title, link: "/maintenance" });
          break;
        case "simulator_state":
          liveStore.update((s) => ({ ...s, simState: d }));
          break;
      }
    };

    const connect = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws?token=${encodeURIComponent(getToken() || "")}`);
      ws.onopen = () => {
        retry = 0;
        liveStore.update((s) => ({ ...s, connected: true }), true);
      };
      ws.onmessage = (ev) => {
        try {
          handle(JSON.parse(ev.data));
        } catch {
          /* ignore */
        }
      };
      ws.onclose = () => {
        liveStore.update((s) => ({ ...s, connected: false }), true);
        if (!closed) {
          retry = Math.min(retry + 1, 6);
          reconnectTimer = window.setTimeout(connect, 500 * 2 ** retry);
        }
      };
    };
    connect();
    return () => {
      closed = true;
      window.clearTimeout(reconnectTimer);
      ws?.close();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled]);

  return (
    <Ctx.Provider value={{ toasts, pushToast, dismissToast, desktopNotify, setDesktopNotify }}>{children}</Ctx.Provider>
  );
}

export const useLiveCtx = () => useContext(Ctx);
export const useLive = () => useSyncExternalStore(liveStore.subscribe, liveStore.getSnapshot);
export function useLiveMessages(fn: Listener) {
  const ref = useRef(fn);
  ref.current = fn;
  useEffect(() => liveStore.onMessage((m) => ref.current(m)), []);
}
export function markAlertsRead() {
  liveStore.update((s) => ({ ...s, unread: 0 }), true);
}
