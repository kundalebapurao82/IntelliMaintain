import { Area, AreaChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { fmtNum } from "../../lib/format";

export interface Point {
  t: number; // epoch ms
  v: number | null;
}

export interface Threshold {
  value: number;
  label: string;
  tone: "warning" | "critical" | "serious" | "good";
}

const TONE: Record<Threshold["tone"], string> = {
  good: "var(--good)",
  warning: "var(--warning)",
  serious: "var(--serious)",
  critical: "var(--critical)",
};

function fmtTick(t: number, spanMs: number) {
  const d = new Date(t);
  return spanMs > 36 * 3600e3
    ? d.toLocaleDateString(undefined, { day: "2-digit", month: "short" })
    : d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}

/** Single-measure time series (one y-axis per chart; use small multiples for several measures). */
export function TimeSeriesChart({ data, color, unit, name, thresholds = [], height = 190, digits = 2, domain, id }: {
  data: Point[];
  color: string;
  unit: string;
  name: string;
  thresholds?: Threshold[];
  height?: number;
  digits?: number;
  domain?: [number | "auto" | "dataMin" | "dataMax", number | "auto" | "dataMin" | "dataMax"];
  id: string;
}) {
  const span = data.length > 1 ? data[data.length - 1].t - data[0].t : 0;
  const values = data.map((d) => d.v).filter((v): v is number => v != null);
  const maxV = values.length ? Math.max(...values) : 0;
  // always show the nearest limit; show higher limits once the data approaches them
  const visible = [...thresholds].sort((a, b) => a.value - b.value).filter((th, i) => i === 0 || th.value <= maxV * 1.6);
  const yMax = Math.max(maxV, ...visible.map((t) => t.value)) * 1.08;

  return (
    <div style={{ height }} className="w-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -8 }}>
          <defs>
            <linearGradient id={`fill-${id}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.14} />
              <stop offset="100%" stopColor={color} stopOpacity={0.02} />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} stroke="var(--grid)" strokeWidth={1} />
          <XAxis dataKey="t" type="number" scale="time" domain={["dataMin", "dataMax"]} tickCount={6}
            tickFormatter={(t) => fmtTick(t, span)} stroke="var(--line-strong)" tick={{ fill: "var(--axis)", fontSize: 11 }}
            tickLine={false} axisLine={{ stroke: "var(--line-strong)" }} minTickGap={40} />
          <YAxis width={46} domain={domain || [0, yMax || "auto"]} tick={{ fill: "var(--axis)", fontSize: 11 }} tickLine={false}
            axisLine={false} tickFormatter={(v) => fmtNum(v, v >= 100 ? 0 : 1)} allowDecimals />
          {visible.map((th) => (
            <ReferenceLine key={th.label} y={th.value} stroke={TONE[th.tone]} strokeWidth={1}
              label={{ value: th.label, position: "insideTopRight", fill: "var(--ink-2)", fontSize: 10 }} ifOverflow="extendDomain" />
          ))}
          <Tooltip
            cursor={{ stroke: "var(--line-strong)", strokeWidth: 1 }}
            content={({ active, payload }) => {
              if (!active || !payload?.length) return null;
              const p = payload[0].payload as Point;
              return (
                <div className="card px-3 py-2 text-xs shadow-lg">
                  <div className="text-muted">{new Date(p.t).toLocaleString(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit", day: "2-digit", month: "short" })}</div>
                  <div className="flex items-center gap-1.5 mt-0.5">
                    <span className="inline-block w-2.5 h-0.5 rounded" style={{ background: color }} />
                    <span className="text-ink-2">{name}</span>
                    <span className="font-semibold text-ink tabular">{fmtNum(p.v, digits)} {unit}</span>
                  </div>
                </div>
              );
            }}
          />
          <Area type="monotone" dataKey="v" stroke={color} strokeWidth={2} fill={`url(#fill-${id})`} isAnimationActive={false}
            dot={false} activeDot={{ r: 4, fill: color, stroke: "var(--surface)", strokeWidth: 2 }} connectNulls />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
