import { BrainCircuit, Info, Play, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Card, ErrorNote, PageHeader, Spinner, StatTile } from "../components/ui";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { fmtTime, titleCase } from "../lib/format";
import { useFetch } from "../lib/hooks";
import { useLiveMessages } from "../lib/live";
import { FAULT_LABELS } from "../lib/types";

function Bars({ data, max, digits = 3 }: { data: Record<string, number>; max?: number; digits?: number }) {
  const rows = Object.entries(data);
  const m = max ?? Math.max(...rows.map(([, v]) => v), 1e-9);
  return (
    <div className="space-y-2">
      {rows.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[minmax(0,10rem)_1fr_3.5rem] items-center gap-3">
          <span className="text-xs text-ink-2 truncate font-mono">{k}</span>
          <div className="h-3"><div className="h-3 rounded-r" style={{ width: `${(v / m) * 100}%`, background: "var(--series-1)" }} /></div>
          <span className="text-xs text-right tabular text-ink-2">{v.toFixed(digits)}</span>
        </div>
      ))}
    </div>
  );
}

function Confusion({ labels, matrix, names }: { labels: string[]; matrix: number[][]; names?: Record<string, string> }) {
  const rowSums = matrix.map((r) => r.reduce((a, b) => a + b, 0) || 1);
  // sequential single-hue ramp (light -> dark) for row-normalised counts
  const ramp = ["#f3f7fd", "#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95"];
  return (
    <div className="overflow-x-auto">
      <table className="text-xs border-separate border-spacing-0.5">
        <thead>
          <tr>
            <th className="text-left text-muted font-medium pr-2 align-bottom">actual ↓ / predicted →</th>
            {labels.map((l) => <th key={l} className="text-muted font-medium px-1 pb-1 max-w-20 align-bottom">{names?.[l] || titleCase(l)}</th>)}
          </tr>
        </thead>
        <tbody>
          {matrix.map((row, i) => (
            <tr key={labels[i]}>
              <th className="text-left text-ink-2 font-medium pr-2 whitespace-nowrap">{names?.[labels[i]] || titleCase(labels[i])}</th>
              {row.map((v, j) => {
                const frac = v / rowSums[i];
                const idx = Math.min(ramp.length - 1, Math.round(frac * (ramp.length - 1)));
                return (
                  <td key={j} className="w-16 h-9 text-center rounded tabular" title={`${v} windows (${(frac * 100).toFixed(1)}%)`}
                    style={{ background: ramp[idx], color: idx >= 4 ? "#fff" : "#0b0b0b" }}>
                    {(frac * 100).toFixed(0)}%
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function Models() {
  const { can } = useAuth();
  const { data, error, reload } = useFetch<any>("/api/models", []);
  const [log, setLog] = useState<string[]>([]);
  const [running, setRunning] = useState(false);
  useLiveMessages((m) => {
    if (m.type === "training_log") setLog((l) => [...l.slice(-80), m.data.line]);
    if (m.type === "training_done") {
      setRunning(false);
      reload();
    }
  });
  const retrain = async (dl: boolean) => {
    setLog([]);
    setRunning(true);
    try {
      await api("/api/models/retrain", { method: "POST", json: { deep_learning: dl } });
    } catch (e: any) {
      setRunning(false);
      setLog([String(e.message)]);
    }
  };

  if (error) return <ErrorNote error={error} />;
  if (!data) return <Spinner />;
  const pm = data.metrics.predictive;
  const dl = data.metrics.predictive_dl;
  const ids = data.metrics.ids;

  return (
    <div className="space-y-4">
      <PageHeader title="Machine learning models"
        subtitle={`Active version ${data.active_version} · serving backend: ${data.backend}`}
        actions={can("admin") && <>
          <button className="btn" disabled={running || data.training?.running} onClick={() => retrain(false)}><Play size={14} /> Retrain</button>
          <button className="btn" disabled={running || data.training?.running} onClick={() => retrain(true)}><BrainCircuit size={14} /> Retrain + deep learning</button>
        </>} />

      <div className="rounded-lg border border-line bg-surface px-4 py-3 text-sm text-ink-2 flex gap-2">
        <Info size={16} className="shrink-0 mt-0.5 text-accent" />
        <p>Models are trained on a physics-informed run-to-failure dataset generated from the same degradation model that drives the virtual sensor fleet
          ({pm?.dataset.windows.toLocaleString()} windows from {pm?.dataset.trajectories} simulated machine lives, split by machine so test machines are unseen).
          Metrics describe performance on that synthetic data; re-validate and retrain with real readings and confirmed root causes from closed work orders once hardware is installed.</p>
      </div>

      {(running || log.length > 0) && (
        <Card title={running ? "Training in progress…" : "Training log"}>
          <pre className="text-[11px] font-mono bg-surface-2 rounded-lg p-3 max-h-60 overflow-auto whitespace-pre-wrap">{log.join("\n") || "starting…"}</pre>
        </Card>
      )}

      {pm && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <StatTile label="Failure risk ROC-AUC" value={pm.failure_risk.test.roc_auc.toFixed(3)} sub={`F1 ${pm.failure_risk.test.f1} · ${titleCase(pm.failure_risk.selected)}`} />
            <StatTile label="Fault type accuracy" value={`${(pm.fault_type.test.accuracy * 100).toFixed(1)}%`} sub={`macro-F1 ${pm.fault_type.test.macro_f1} · 5 classes`} />
            <StatTile label="RUL mean abs. error" value={`${pm.rul.test.mae_hours.toFixed(0)} h`} sub={`${pm.rul.test.mae_hours_rul_below_300} h when RUL < 300 h · R² ${pm.rul.test.r2}`} />
            <StatTile label="Anomaly detector AUC" value={pm.anomaly.test_roc_auc_degraded_vs_rest?.toFixed(3) ?? "-"} sub="degraded vs. healthy windows" />
          </div>

          <div className="grid lg:grid-cols-3 gap-4">
            <Card title="Failure-risk classifier" subtitle={`P(failure within ${pm.dataset.horizon_hours} h) · test split`}>
              <dl className="grid grid-cols-3 gap-2 text-sm mb-4">
                {["roc_auc", "precision", "recall", "f1", "accuracy", "brier"].map((k) => (
                  <div key={k}><dt className="text-[11px] text-muted uppercase">{k.replace("_", "-")}</dt><dd className="tabular font-medium">{pm.failure_risk.test[k]}</dd></div>
                ))}
              </dl>
              <p className="text-xs text-muted mb-2">Candidates (validation ROC-AUC)</p>
              <Bars data={pm.failure_risk.val_roc_auc} max={1} />
            </Card>
            <Card title="RUL regressor" subtitle="Remaining useful life · candidates compared on validation RMSE (lower is better)">
              <dl className="grid grid-cols-3 gap-2 text-sm mb-4">
                <div><dt className="text-[11px] text-muted">MAE</dt><dd className="tabular font-medium">{pm.rul.test.mae_hours} h</dd></div>
                <div><dt className="text-[11px] text-muted">RMSE</dt><dd className="tabular font-medium">{pm.rul.test.rmse_hours} h</dd></div>
                <div><dt className="text-[11px] text-muted">R²</dt><dd className="tabular font-medium">{pm.rul.test.r2}</dd></div>
              </dl>
              <Bars data={pm.rul.val_rmse_hours} digits={1} />
              <p className="text-[11px] text-muted mt-3">Selected: {titleCase(pm.rul.selected)}. PCA + MLP follows Kang et al. (2021).</p>
            </Card>
            <Card title="Most informative features" subtitle="Random-forest importance for failure risk">
              <Bars data={Object.fromEntries(Object.entries(pm.failure_risk.feature_importance).slice(0, 9)) as Record<string, number>} />
            </Card>
          </div>

          <div className="grid lg:grid-cols-[1fr_20rem] gap-4">
            <Card title="Fault-type classifier - confusion matrix" subtitle="Row-normalised, test split">
              <Confusion labels={pm.fault_type.labels} matrix={pm.fault_type.confusion_matrix} names={FAULT_LABELS} />
            </Card>
            <Card title="Per-class F1">
              <Bars data={Object.fromEntries(Object.entries(pm.fault_type.test.per_class_f1).map(([k, v]) => [FAULT_LABELS[k] || k, v as number])) as Record<string, number>} max={1} />
            </Card>
          </div>
        </>
      )}

      {dl && (
        <Card title="Deep learning comparison (PyTorch multi-task 1D-CNN + GRU)" subtitle={dl.architecture}>
          <div className="overflow-x-auto">
            <table className="text-sm min-w-[480px]">
              <thead><tr className="text-xs text-muted text-left"><th className="pr-6 py-1 font-medium">Task</th><th className="pr-6 font-medium">Metric</th><th className="pr-6 font-medium">scikit-learn</th><th className="font-medium">Deep learning</th></tr></thead>
              <tbody className="tabular">
                <tr><td className="pr-6 py-1">Failure risk</td><td className="pr-6">ROC-AUC</td><td className="pr-6">{pm?.failure_risk.test.roc_auc}</td><td>{dl.failure_risk.roc_auc}</td></tr>
                <tr><td className="pr-6 py-1">RUL</td><td className="pr-6">RMSE (h)</td><td className="pr-6">{pm?.rul.test.rmse_hours}</td><td>{dl.rul.rmse_hours}</td></tr>
                <tr><td className="pr-6 py-1">Fault type</td><td className="pr-6">accuracy</td><td className="pr-6">{pm?.fault_type.test.accuracy}</td><td>{dl.fault_type.accuracy}</td></tr>
              </tbody>
            </table>
          </div>
          <p className="text-[11px] text-muted mt-2">Serve it with PREDICTION_BACKEND=dl or ensemble in backend/.env.</p>
        </Card>
      )}

      {ids && (
        <div className="grid lg:grid-cols-2 gap-4">
          <Card title={<span className="inline-flex items-center gap-1.5"><ShieldCheck size={15} /> IDS attack classifier (RandomForest)</span>}
            subtitle={`${ids.samples.toLocaleString()} synthetic MQTT traffic windows · trained ${fmtTime(ids.trained_at, true)}`}>
            <dl className="grid grid-cols-2 gap-2 text-sm mb-3">
              <div><dt className="text-[11px] text-muted">Accuracy</dt><dd className="tabular font-medium">{ids.random_forest.accuracy}</dd></div>
              <div><dt className="text-[11px] text-muted">Macro-F1</dt><dd className="tabular font-medium">{ids.random_forest.macro_f1}</dd></div>
            </dl>
            <Confusion labels={ids.classes} matrix={ids.random_forest.confusion_matrix} />
          </Card>
          <Card title="IDS anomaly detector & features" subtitle="IsolationForest trained on normal traffic only">
            <dl className="grid grid-cols-2 gap-2 text-sm mb-4">
              <div><dt className="text-[11px] text-muted">Detection rate</dt><dd className="tabular font-medium">{(ids.isolation_forest.detection_rate * 100).toFixed(1)}%</dd></div>
              <div><dt className="text-[11px] text-muted">False positive rate</dt><dd className="tabular font-medium">{(ids.isolation_forest.false_positive_rate * 100).toFixed(2)}%</dd></div>
            </dl>
            <Bars data={Object.fromEntries(Object.entries(ids.feature_importance).slice(0, 8)) as Record<string, number>} />
            <p className="text-[11px] text-muted mt-3">Synthetic attack traffic is highly separable because sequence numbers, signatures and timestamps expose most attacks; expect lower scores on real network captures.</p>
          </Card>
        </div>
      )}
    </div>
  );
}
