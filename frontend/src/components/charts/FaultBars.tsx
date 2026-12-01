import { FAULT_LABELS } from "../../lib/types";

/** Horizontal bars for fault-class probabilities (magnitude of one measure, single hue). */
export function FaultBars({ probs }: { probs: Record<string, number> | undefined }) {
  if (!probs) return <p className="text-sm text-muted">No prediction yet.</p>;
  const rows = Object.entries(probs).sort((a, b) => b[1] - a[1]);
  const top = rows[0]?.[0];
  return (
    <div className="space-y-2.5" role="table" aria-label="Fault probabilities">
      {rows.map(([k, v]) => (
        <div key={k} role="row" className="grid grid-cols-[minmax(0,9.5rem)_1fr_3rem] items-center gap-3">
          <span role="cell" className={`text-xs truncate ${k === top ? "text-ink font-medium" : "text-ink-2"}`}>{FAULT_LABELS[k] || k}</span>
          <div role="cell" className="h-3 rounded-r bg-transparent">
            <div className="h-3 rounded-r" style={{
              width: `${Math.max(v * 100, 0.8)}%`,
              background: k === top ? "var(--series-1)" : "color-mix(in srgb, var(--series-1) 45%, var(--surface))",
              transition: "width 0.5s",
            }} />
          </div>
          <span role="cell" className="text-xs text-right tabular text-ink-2">{(v * 100).toFixed(0)}%</span>
        </div>
      ))}
    </div>
  );
}
