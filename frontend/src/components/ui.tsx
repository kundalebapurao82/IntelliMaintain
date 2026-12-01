import clsx from "clsx";
import { AlertOctagon, AlertTriangle, CheckCircle2, CircleHelp, Info, Loader2, ShieldAlert, WifiOff, X } from "lucide-react";
import { useEffect, type ReactNode } from "react";
import type { Status } from "../lib/types";

export function Card({ children, className, title, action, subtitle }: {
  children: ReactNode; className?: string; title?: ReactNode; action?: ReactNode; subtitle?: ReactNode;
}) {
  return (
    <section className={clsx("card", className)}>
      {(title || action) && (
        <header className="flex items-start justify-between gap-3 px-4 pt-3.5 pb-2">
          <div className="min-w-0">
            {title && <h2 className="text-sm font-semibold text-ink">{title}</h2>}
            {subtitle && <p className="text-xs text-muted mt-0.5">{subtitle}</p>}
          </div>
          {action && <div className="shrink-0">{action}</div>}
        </header>
      )}
      <div className={clsx(title || action ? "px-4 pb-4" : "p-4")}>{children}</div>
    </section>
  );
}

const STATUS_STYLE: Record<string, { cls: string; icon: typeof CheckCircle2; label: string }> = {
  healthy: { cls: "bg-good-soft text-good-ink", icon: CheckCircle2, label: "Healthy" },
  warning: { cls: "bg-warning-soft text-warning-ink", icon: AlertTriangle, label: "Warning" },
  critical: { cls: "bg-critical-soft text-critical-ink", icon: AlertOctagon, label: "Critical" },
  offline: { cls: "bg-surface-3 text-ink-2", icon: WifiOff, label: "Offline" },
  unknown: { cls: "bg-surface-3 text-ink-2", icon: CircleHelp, label: "No data" },
};

export function StatusBadge({ status, className }: { status: Status | "offline" | string | undefined; className?: string }) {
  const s = STATUS_STYLE[status || "unknown"] || STATUS_STYLE.unknown;
  const Icon = s.icon;
  return (
    <span className={clsx("inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium", s.cls, className)}>
      <Icon size={13} strokeWidth={2.2} aria-hidden />
      {s.label}
    </span>
  );
}

const SEV_STYLE: Record<string, { cls: string; icon: typeof Info }> = {
  info: { cls: "bg-accent-soft text-accent", icon: Info },
  low: { cls: "bg-surface-3 text-ink-2", icon: Info },
  warning: { cls: "bg-warning-soft text-warning-ink", icon: AlertTriangle },
  medium: { cls: "bg-warning-soft text-warning-ink", icon: AlertTriangle },
  high: { cls: "bg-serious-soft text-serious-ink", icon: ShieldAlert },
  critical: { cls: "bg-critical-soft text-critical-ink", icon: AlertOctagon },
};

export function SeverityBadge({ severity, className }: { severity: string; className?: string }) {
  const s = SEV_STYLE[severity] || SEV_STYLE.info;
  const Icon = s.icon;
  return (
    <span className={clsx("inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium capitalize", s.cls, className)}>
      <Icon size={12} strokeWidth={2.2} aria-hidden />
      {severity}
    </span>
  );
}

export function StatTile({ label, value, sub, icon, tone }: {
  label: string; value: ReactNode; sub?: ReactNode; icon?: ReactNode; tone?: "good" | "warning" | "critical" | "neutral";
}) {
  return (
    <div className="card px-4 py-3.5 min-w-0">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-ink-2 truncate">{label}</span>
        {icon && (
          <span className={clsx("shrink-0", {
            "text-good-ink": tone === "good", "text-warning-ink": tone === "warning",
            "text-critical-ink": tone === "critical", "text-muted": !tone || tone === "neutral",
          })}>{icon}</span>
        )}
      </div>
      <div className="mt-1.5 text-2xl font-semibold text-ink leading-tight">{value}</div>
      {sub && <div className="mt-1 text-xs text-muted line-clamp-2">{sub}</div>}
    </div>
  );
}

/** Radial health meter: fill colour carries severity, track is a lighter step. */
export function HealthRing({ value, size = 64, stroke = 7 }: { value: number | null | undefined; size?: number; stroke?: number }) {
  const v = value ?? 0;
  const r = (size - stroke) / 2;
  const c = 2 * Math.PI * r;
  const color = value == null ? "var(--line-strong)" : v >= 75 ? "var(--good)" : v >= 50 ? "var(--warning)" : "var(--critical)";
  return (
    <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`Health index ${value ?? "unknown"}`}>
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--surface-3)" strokeWidth={stroke} />
      <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke={color} strokeWidth={stroke} strokeLinecap="round"
        strokeDasharray={`${(c * v) / 100} ${c}`} transform={`rotate(-90 ${size / 2} ${size / 2})`}
        style={{ transition: "stroke-dasharray 0.6s ease" }} />
      <text x="50%" y="50%" dominantBaseline="central" textAnchor="middle" fill="var(--ink)"
        fontSize={size * 0.28} fontWeight={600}>{value == null ? "–" : Math.round(v)}</text>
    </svg>
  );
}

export function Meter({ value, max = 1, tone }: { value: number; max?: number; tone?: "good" | "warning" | "critical" | "accent" }) {
  const pct = Math.max(0, Math.min(100, (value / max) * 100));
  const color = tone === "good" ? "var(--good)" : tone === "warning" ? "var(--warning)" : tone === "critical" ? "var(--critical)" : "var(--accent)";
  return (
    <div className="h-1.5 w-full rounded-full bg-surface-3 overflow-hidden">
      <div className="h-full rounded-full" style={{ width: `${pct}%`, background: color, transition: "width 0.5s" }} />
    </div>
  );
}

export function Spinner({ label }: { label?: string }) {
  return (
    <div className="flex items-center justify-center gap-2 py-10 text-sm text-muted">
      <Loader2 size={16} className="animate-spin" /> {label || "Loading…"}
    </div>
  );
}

export function EmptyState({ icon, title, children }: { icon?: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center text-center py-10 px-4 gap-2">
      {icon && <div className="text-muted">{icon}</div>}
      <p className="text-sm font-medium text-ink">{title}</p>
      {children && <div className="text-xs text-muted max-w-md">{children}</div>}
    </div>
  );
}

export function ErrorNote({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="rounded-lg bg-critical-soft text-critical-ink text-sm px-3 py-2">{error}</div>;
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3 mb-5">
      <div className="min-w-0">
        <h1 className="text-xl font-semibold text-ink">{title}</h1>
        {subtitle && <p className="text-sm text-ink-2 mt-0.5">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Modal({ open, onClose, title, children, wide }: {
  open: boolean; onClose: () => void; title: string; children: ReactNode; wide?: boolean;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start sm:items-center justify-center bg-black/40 p-3 overflow-y-auto" onMouseDown={onClose}>
      <div role="dialog" aria-modal="true" aria-label={title}
        className={clsx("card w-full shadow-xl my-6", wide ? "max-w-3xl" : "max-w-lg")} onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center justify-between px-5 py-3 border-b border-line">
          <h2 className="text-base font-semibold">{title}</h2>
          <button className="p-1 rounded hover:bg-surface-2 text-ink-2" onClick={onClose} aria-label="Close"><X size={18} /></button>
        </div>
        <div className="p-5">{children}</div>
      </div>
    </div>
  );
}

export function Segmented<T extends string | number>({ options, value, onChange }: {
  options: { value: T; label: string }[]; value: T; onChange: (v: T) => void;
}) {
  return (
    <div className="inline-flex rounded-lg border border-line-strong bg-surface p-0.5" role="radiogroup">
      {options.map((o) => (
        <button key={String(o.value)} role="radio" aria-checked={o.value === value} onClick={() => onChange(o.value)}
          className={clsx("px-2.5 py-1 text-xs font-medium rounded-md transition-colors",
            o.value === value ? "bg-accent text-accent-ink" : "text-ink-2 hover:bg-surface-2")}>
          {o.label}
        </button>
      ))}
    </div>
  );
}
