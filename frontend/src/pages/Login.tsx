import { Activity, Lock, ShieldCheck, Sparkles, TrendingDown } from "lucide-react";
import { useState } from "react";
import { useAuth } from "../lib/auth";

const DEMO = [
  { u: "admin", p: "admin123", role: "Admin - devices, security, simulation" },
  { u: "engineer", p: "engineer123", role: "Engineer - alerts, work orders, AI" },
  { u: "viewer", p: "viewer123", role: "Viewer - read only" },
];

export default function Login() {
  const { login } = useAuth();
  const [username, setUsername] = useState("engineer");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(username, password);
    } catch (err: any) {
      setError(err.message || "Login failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-full grid lg:grid-cols-[1.1fr_1fr]">
      <div className="hidden lg:flex flex-col justify-between bg-nav text-nav-ink p-12">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-[#1c5cab] flex items-center justify-center"><Activity className="text-white" size={22} /></div>
          <span className="text-white text-lg font-semibold">IntelliMaintain</span>
        </div>
        <div className="max-w-lg">
          <h1 className="text-white text-3xl font-semibold leading-tight">Know which machine will fail - before it stops your line.</h1>
          <p className="mt-4 text-base opacity-80">Secure IoT condition monitoring, ML failure prediction and an AI diagnostic assistant for small and mid-sized plants.</p>
          <ul className="mt-8 space-y-4 text-sm">
            <li className="flex gap-3"><TrendingDown size={18} className="shrink-0 text-white" /> Failure risk, remaining useful life and fault type for every machine, updated live.</li>
            <li className="flex gap-3"><ShieldCheck size={18} className="shrink-0 text-white" /> TLS-encrypted MQTT, signed telemetry and intrusion detection on every message.</li>
            <li className="flex gap-3"><Sparkles size={18} className="shrink-0 text-white" /> Ask questions in plain language, grounded in your data and maintenance manuals.</li>
          </ul>
        </div>
        <p className="text-xs opacity-60">IoT Capstone Project 2026 · DKTE Society's Textile &amp; Engineering Institute, Ichalkaranji</p>
      </div>
      <div className="flex items-center justify-center p-6">
        <div className="w-full max-w-sm">
          <div className="lg:hidden flex items-center gap-2 mb-8">
            <div className="w-9 h-9 rounded-xl bg-[#1c5cab] flex items-center justify-center"><Activity className="text-white" size={20} /></div>
            <span className="text-lg font-semibold">IntelliMaintain</span>
          </div>
          <h2 className="text-2xl font-semibold">Sign in</h2>
          <p className="text-sm text-ink-2 mt-1">Use your plant account to open the monitoring console.</p>
          <form onSubmit={submit} className="mt-6 space-y-4">
            <div>
              <label className="label" htmlFor="u">Username</label>
              <input id="u" className="input" value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="username" required />
            </div>
            <div>
              <label className="label" htmlFor="p">Password</label>
              <input id="p" type="password" className="input" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required />
            </div>
            {error && <p className="text-sm text-critical-ink">{error}</p>}
            <button className="btn btn-primary w-full justify-center py-2" disabled={busy}>
              <Lock size={15} /> {busy ? "Signing in…" : "Sign in"}
            </button>
          </form>
          <div className="mt-8 card p-3">
            <p className="text-xs font-medium text-ink-2 mb-2">Demo accounts (change passwords before production use)</p>
            <div className="space-y-1">
              {DEMO.map((d) => (
                <button key={d.u} type="button" className="w-full text-left rounded-md px-2 py-1.5 hover:bg-surface-2"
                  onClick={() => { setUsername(d.u); setPassword(d.p); }}>
                  <span className="text-sm font-medium font-mono">{d.u}</span>
                  <span className="text-xs text-muted"> / {d.p}</span>
                  <span className="block text-[11px] text-muted">{d.role}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
