export function parseTs(ts: string | number | null | undefined): Date | null {
  if (ts === null || ts === undefined) return null;
  if (typeof ts === "number") return new Date(ts > 1e12 ? ts : ts * 1000);
  // backend timestamps are naive UTC
  const iso = /[zZ]|[+-]\d\d:?\d\d$/.test(ts) ? ts : ts + "Z";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? null : d;
}

export function timeAgo(ts: string | number | null | undefined): string {
  const d = parseTs(ts);
  if (!d) return "never";
  const s = Math.round((Date.now() - d.getTime()) / 1000);
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  return `${Math.floor(s / 86400)}d ago`;
}

export function fmtTime(ts: string | number | null | undefined, withDate = false): string {
  const d = parseTs(ts);
  if (!d) return "-";
  return d.toLocaleString(undefined, withDate
    ? { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }
    : { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function fmtNum(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  return v.toLocaleString(undefined, { maximumFractionDigits: digits, minimumFractionDigits: digits });
}

export function fmtPct(v: number | null | undefined, digits = 0): string {
  if (v === null || v === undefined) return "-";
  return `${(v * 100).toFixed(digits)}%`;
}

export function fmtRul(hours: number | null | undefined): string {
  if (hours === null || hours === undefined) return "-";
  if (hours >= 990) return "> 40 days";
  if (hours >= 72) return `${Math.round(hours / 24)} days`;
  return `${Math.round(hours)} h`;
}

export function titleCase(s: string): string {
  return s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}
