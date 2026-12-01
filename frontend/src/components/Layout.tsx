import clsx from "clsx";
import {
  Activity, Bell, BellRing, Bot, BrainCircuit, Cpu, FlaskConical, LayoutDashboard, LogOut, Menu, Moon, ShieldCheck,
  Siren, Sun, Wrench, X,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { timeAgo } from "../lib/format";
import { useFetch } from "../lib/hooks";
import { markAlertsRead, useLive, useLiveCtx } from "../lib/live";
import type { Alert } from "../lib/types";
import { SeverityBadge } from "./ui";

const NAV = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/alerts", label: "Alerts", icon: Siren },
  { to: "/assistant", label: "AI Assistant", icon: Bot },
  { to: "/maintenance", label: "Maintenance", icon: Wrench },
  { to: "/security", label: "Security & IDS", icon: ShieldCheck },
  { to: "/devices", label: "Devices", icon: Cpu },
  { to: "/models", label: "ML Models", icon: BrainCircuit },
  { to: "/lab", label: "Simulation Lab", icon: FlaskConical },
];

function useTheme() {
  const [theme, setTheme] = useState<"light" | "dark" | "system">(() => {
    try {
      return (localStorage.getItem("im_theme") as any) || "system";
    } catch {
      return "system";
    }
  });
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "system") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("im_theme", theme);
    } catch {
      /* ignore */
    }
  }, [theme]);
  const isDark = theme === "dark" || (theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  return { isDark, toggle: () => setTheme(isDark ? "light" : "dark") };
}

function Notifications() {
  const [open, setOpen] = useState(false);
  const live = useLive();
  const { desktopNotify, setDesktopNotify } = useLiveCtx();
  const { data } = useFetch<Alert[]>(open ? "/api/alerts?status=active&limit=12" : null, [open, live.alertVersion]);
  const navigate = useNavigate();
  return (
    <div className="relative">
      <button className="relative p-2 rounded-lg hover:bg-surface-2 text-ink-2" aria-label="Notifications"
        onClick={() => { setOpen(!open); markAlertsRead(); }}>
        {live.unread > 0 ? <BellRing size={19} /> : <Bell size={19} />}
        {live.unread > 0 && (
          <span className="absolute -top-0.5 -right-0.5 min-w-4 h-4 px-1 rounded-full bg-critical text-white text-[10px] font-semibold flex items-center justify-center">
            {live.unread > 99 ? "99+" : live.unread}
          </span>
        )}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-30" onClick={() => setOpen(false)} />
          <div className="absolute right-0 mt-2 w-[min(24rem,calc(100vw-1.5rem))] card shadow-xl z-40 overflow-hidden">
            <div className="flex items-center justify-between px-4 py-2.5 border-b border-line">
              <span className="text-sm font-semibold">Active alerts</span>
              <label className="flex items-center gap-1.5 text-xs text-ink-2 cursor-pointer">
                <input type="checkbox" checked={desktopNotify} onChange={(e) => setDesktopNotify(e.target.checked)} />
                Desktop notifications
              </label>
            </div>
            <div className="max-h-96 overflow-y-auto divide-y divide-line">
              {!data && <p className="p-4 text-sm text-muted">Loading…</p>}
              {data?.length === 0 && <p className="p-4 text-sm text-muted">No active alerts.</p>}
              {data?.map((a) => (
                <button key={a.id} className="w-full text-left px-4 py-2.5 hover:bg-surface-2"
                  onClick={() => { setOpen(false); navigate(`/alerts?focus=${a.id}`); }}>
                  <div className="flex items-center justify-between gap-2">
                    <SeverityBadge severity={a.severity} />
                    <span className="text-[11px] text-muted">{timeAgo(a.updated_at)}</span>
                  </div>
                  <p className="text-sm text-ink mt-1 line-clamp-2">{a.title}</p>
                </button>
              ))}
            </div>
            <Link to="/alerts" onClick={() => setOpen(false)} className="block text-center text-xs font-medium text-accent py-2 border-t border-line hover:bg-surface-2">
              View all alerts
            </Link>
          </div>
        </>
      )}
    </div>
  );
}

function Toasts() {
  const { toasts, dismissToast } = useLiveCtx();
  const navigate = useNavigate();
  return (
    <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 w-[min(22rem,calc(100vw-2rem))]" aria-live="polite">
      {toasts.map((t) => (
        <div key={t.id} className={clsx("card shadow-lg p-3 flex gap-2.5 border-l-0",
          t.severity === "critical" && "ring-1 ring-critical/50")}>
          <div className="pt-0.5">
            <SeverityBadge severity={t.severity === "success" ? "info" : t.severity} />
          </div>
          <button className="flex-1 min-w-0 text-left" onClick={() => { if (t.link) navigate(t.link); dismissToast(t.id); }}>
            <p className="text-sm font-medium text-ink line-clamp-2">{t.title}</p>
            {t.body && <p className="text-xs text-ink-2 mt-0.5 line-clamp-2">{t.body}</p>}
          </button>
          <button className="text-muted hover:text-ink self-start" onClick={() => dismissToast(t.id)} aria-label="Dismiss"><X size={15} /></button>
        </div>
      ))}
    </div>
  );
}

export function Layout() {
  const { user, logout } = useAuth();
  const live = useLive();
  const { isDark, toggle } = useTheme();
  const [mobileOpen, setMobileOpen] = useState(false);
  const location = useLocation();
  const { data: overview } = useFetch<{ plant: string; kpis: { open_alerts: number } }>("/api/overview", [live.alertVersion], 30000);
  useEffect(() => setMobileOpen(false), [location.pathname]);

  const sidebar = (
    <nav className="flex flex-col h-full bg-nav text-nav-ink">
      <div className="flex items-center gap-2.5 px-5 h-15 shrink-0">
        <div className="w-8 h-8 rounded-lg bg-[#1c5cab] flex items-center justify-center"><Activity size={18} className="text-white" /></div>
        <div className="leading-tight">
          <div className="text-white font-semibold text-[15px]">IntelliMaintain</div>
          <div className="text-[11px] opacity-70">Predictive maintenance</div>
        </div>
      </div>
      <div className="flex-1 overflow-y-auto px-3 py-3 space-y-0.5">
        {NAV.map(({ to, label, icon: Icon, end }) => (
          <NavLink key={to} to={to} end={end}
            className={({ isActive }) => clsx("flex items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors",
              isActive ? "bg-nav-active text-white font-medium" : "hover:bg-white/5 hover:text-white")}>
            <Icon size={17} />
            <span className="flex-1">{label}</span>
            {to === "/alerts" && !!overview?.kpis.open_alerts && (
              <span className="text-[11px] rounded-full bg-white/10 px-1.5 py-0.5 tabular">{overview.kpis.open_alerts}</span>
            )}
          </NavLink>
        ))}
      </div>
      <div className="px-5 py-3 text-[11px] opacity-70 border-t border-white/10 space-y-1">
        <div className="flex items-center gap-2">
          <span className={clsx("w-2 h-2 rounded-full", live.connected ? "bg-[#0ca30c] live-dot" : "bg-[#d03b3b]")} />
          {live.connected ? "Live stream connected" : "Reconnecting…"}
        </div>
        <div className="flex items-center gap-2">
          <span className={clsx("w-2 h-2 rounded-full", live.mqttConnected ? "bg-[#0ca30c]" : "bg-[#d03b3b]")} />
          {live.mqttConnected ? "MQTT broker (TLS) connected" : "MQTT broker unreachable"}
        </div>
      </div>
    </nav>
  );

  return (
    <div className="flex h-full">
      <aside className="hidden lg:block w-60 shrink-0">{sidebar}</aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/50" onClick={() => setMobileOpen(false)} />
          <aside className="absolute left-0 top-0 bottom-0 w-64">{sidebar}</aside>
        </div>
      )}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="h-15 shrink-0 flex items-center gap-2 px-3 sm:px-5 border-b border-line bg-surface">
          <button className="lg:hidden p-2 rounded-lg hover:bg-surface-2" onClick={() => setMobileOpen(true)} aria-label="Open menu"><Menu size={20} /></button>
          <div className="min-w-0 flex-1">
            <p className="text-sm font-medium text-ink truncate">{overview?.plant || "IntelliMaintain"}</p>
            <p className="text-[11px] text-muted truncate hidden sm:block">Secure predictive maintenance &amp; conversational diagnostics</p>
          </div>
          <button className="p-2 rounded-lg hover:bg-surface-2 text-ink-2" onClick={toggle} aria-label="Toggle theme">
            {isDark ? <Sun size={18} /> : <Moon size={18} />}
          </button>
          <Notifications />
          <div className="hidden sm:flex items-center gap-2 pl-2 ml-1 border-l border-line">
            <div className="w-8 h-8 rounded-full bg-accent-soft text-accent text-sm font-semibold flex items-center justify-center uppercase">
              {user?.username.slice(0, 2)}
            </div>
            <div className="leading-tight">
              <div className="text-sm text-ink">{user?.full_name || user?.username}</div>
              <div className="text-[11px] text-muted capitalize">{user?.role}</div>
            </div>
          </div>
          <button className="p-2 rounded-lg hover:bg-surface-2 text-ink-2" onClick={logout} aria-label="Sign out" title="Sign out"><LogOut size={18} /></button>
        </header>
        <main className="flex-1 min-h-0 overflow-y-auto">
          <div className="max-w-[1500px] mx-auto px-4 sm:px-6 py-5">
            <Outlet />
          </div>
        </main>
      </div>
      <Toasts />
    </div>
  );
}
