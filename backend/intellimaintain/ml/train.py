"""Train the predictive-maintenance models.

Models (scikit-learn):
  * failure-risk classifier   P(failure within horizon)       RandomForest vs HistGradientBoosting
  * fault-type classifier     5 fault modes                    HistGradientBoosting
  * RUL regressor             remaining useful life (hours)    HistGB vs RandomForest vs PCA+MLP [ref 4]
  * anomaly detector          IsolationForest on healthy data  (robust to unseen fault modes)
Deep learning (PyTorch, optional, `--dl`):
  * multi-task 1D-CNN + GRU over the raw normalised window (see ml/deep.py)

Data is split by trajectory (machine life) so no window of a test machine is seen during
training. Candidates are selected on the validation split; the test split is reported.

Usage:
    python -m intellimaintain.ml.train                  # synthetic data, sklearn models
    python -m intellimaintain.ml.train --dl             # + deep learning model
    python -m intellimaintain.ml.train --quick          # small dataset for CI / smoke tests
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.decomposition import PCA
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    HistGradientBoostingRegressor,
    IsolationForest,
    RandomForestClassifier,
    RandomForestRegressor,
)
from sklearn.metrics import (
    accuracy_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    precision_score,
    r2_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import GroupShuffleSplit
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from intellimaintain.common.config import get_settings
from intellimaintain.ml.dataset import DatasetConfig, generate
from intellimaintain.ml.features import FEATURE_NAMES
from intellimaintain.ml.physics import FAULT_TYPES


def _split(df: pd.DataFrame, seed: int):
    groups = df["trajectory"].values
    outer = GroupShuffleSplit(n_splits=1, test_size=0.30, random_state=seed)
    train_idx, rest_idx = next(outer.split(df, groups=groups))
    inner = GroupShuffleSplit(n_splits=1, test_size=0.50, random_state=seed + 1)
    val_rel, test_rel = next(inner.split(df.iloc[rest_idx], groups=groups[rest_idx]))
    return train_idx, rest_idx[val_rel], rest_idx[test_rel]


def _clf_metrics(y, proba, threshold=0.5):
    pred = (proba >= threshold).astype(int)
    return {
        "roc_auc": round(float(roc_auc_score(y, proba)), 4),
        "accuracy": round(float(accuracy_score(y, pred)), 4),
        "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y, pred, zero_division=0)), 4),
        "brier": round(float(brier_score_loss(y, proba)), 4),
    }


def _reg_metrics(y, pred, cap):
    near = y < 0.3 * cap
    return {
        "mae_hours": round(float(mean_absolute_error(y, pred)), 2),
        "rmse_hours": round(float(np.sqrt(mean_squared_error(y, pred))), 2),
        "r2": round(float(r2_score(y, pred)), 4),
        "mae_hours_rul_below_300": round(float(mean_absolute_error(y[near], pred[near])), 2) if near.any() else None,
    }


def train(cfg: DatasetConfig, out_dir: Path, with_dl: bool = False, log=print) -> dict:
    t0 = time.time()
    log(f"[1/6] Generating synthetic run-to-failure dataset: {cfg.trajectories} machine lives x "
        f"{cfg.snapshots_per_trajectory} windows ...")
    df, seqs = generate(cfg, progress=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    data_dir = get_settings().data_dir / "training"
    data_dir.mkdir(parents=True, exist_ok=True)
    df.to_csv(data_dir / "predictive_windows.csv", index=False)
    log(f"      {len(df)} windows, fault distribution: {df.fault_type.value_counts().to_dict()}")

    tr, va, te = _split(df, cfg.seed)
    X = df[FEATURE_NAMES].values.astype(np.float32)
    y_fail = df["failure_soon"].values
    y_fault = df["fault_type"].values
    y_rul = df["rul_hours"].values.astype(np.float32)
    metrics: dict = {"dataset": {"windows": len(df), "train": len(tr), "val": len(va), "test": len(te),
                                 "trajectories": cfg.trajectories, "window": cfg.window,
                                 "horizon_hours": cfg.horizon_hours, "rul_cap_hours": cfg.rul_cap_hours}}

    # ------------------------------------------------------------------ failure risk
    log("[2/6] Failure-risk classifier (RandomForest vs HistGradientBoosting) ...")
    candidates = {
        "hist_gradient_boosting": HistGradientBoostingClassifier(max_iter=300, learning_rate=0.08, random_state=cfg.seed),
        "random_forest": RandomForestClassifier(n_estimators=250, min_samples_leaf=3, n_jobs=-1, random_state=cfg.seed),
    }
    best_name, best_auc, fail_cmp = None, -1.0, {}
    for name, model in candidates.items():
        model.fit(X[tr], y_fail[tr])
        auc = roc_auc_score(y_fail[va], model.predict_proba(X[va])[:, 1])
        fail_cmp[name] = round(float(auc), 4)
        log(f"      {name:24s} val ROC-AUC={auc:.4f}")
        if auc > best_auc:
            best_name, best_auc = name, auc
    failure_model = candidates[best_name]
    metrics["failure_risk"] = {"selected": best_name, "val_roc_auc": fail_cmp,
                               "test": _clf_metrics(y_fail[te], failure_model.predict_proba(X[te])[:, 1])}
    if hasattr(failure_model, "feature_importances_"):
        imp = failure_model.feature_importances_
    else:
        rf_imp = candidates["random_forest"].feature_importances_
        imp = rf_imp
    metrics["failure_risk"]["feature_importance"] = {
        n: round(float(v), 4) for n, v in sorted(zip(FEATURE_NAMES, imp), key=lambda t: -t[1])
    }

    # ------------------------------------------------------------------ fault type
    log("[3/6] Fault-type classifier ...")
    fault_model = HistGradientBoostingClassifier(max_iter=350, learning_rate=0.08, random_state=cfg.seed)
    fault_model.fit(X[tr], y_fault[tr])
    pred = fault_model.predict(X[te])
    labels = [c for c in FAULT_TYPES if c in set(y_fault)]
    metrics["fault_type"] = {
        "test": {
            "accuracy": round(float(accuracy_score(y_fault[te], pred)), 4),
            "macro_f1": round(float(f1_score(y_fault[te], pred, average="macro")), 4),
            "per_class_f1": {c: round(float(v), 4) for c, v in
                             zip(labels, f1_score(y_fault[te], pred, labels=labels, average=None))},
        },
        "labels": labels,
        "confusion_matrix": confusion_matrix(y_fault[te], pred, labels=labels).tolist(),
    }
    log(f"      accuracy={metrics['fault_type']['test']['accuracy']} macro-F1={metrics['fault_type']['test']['macro_f1']}")

    # ------------------------------------------------------------------ RUL
    log("[4/6] RUL regressor (HistGB vs RandomForest vs PCA+MLP) ...")
    rul_candidates = {
        "hist_gradient_boosting": HistGradientBoostingRegressor(max_iter=400, learning_rate=0.06, random_state=cfg.seed),
        "random_forest": RandomForestRegressor(n_estimators=250, min_samples_leaf=3, n_jobs=-1, random_state=cfg.seed),
        "pca_mlp": make_pipeline(
            StandardScaler(), PCA(n_components=0.98, random_state=cfg.seed),
            MLPRegressor(hidden_layer_sizes=(64, 32), alpha=1e-3, learning_rate_init=2e-3,
                         max_iter=400, early_stopping=True, random_state=cfg.seed),
        ),
    }
    best_rul, best_rmse, rul_cmp = None, float("inf"), {}
    for name, model in rul_candidates.items():
        model.fit(X[tr], y_rul[tr])
        p = np.clip(model.predict(X[va]), 0, cfg.rul_cap_hours)
        rmse = float(np.sqrt(mean_squared_error(y_rul[va], p)))
        rul_cmp[name] = round(rmse, 2)
        log(f"      {name:24s} val RMSE={rmse:.1f} h")
        if rmse < best_rmse:
            best_rul, best_rmse = name, rmse
    rul_model = rul_candidates[best_rul]
    rul_test = np.clip(rul_model.predict(X[te]), 0, cfg.rul_cap_hours)
    metrics["rul"] = {"selected": best_rul, "val_rmse_hours": rul_cmp,
                      "test": _reg_metrics(y_rul[te], rul_test, cfg.rul_cap_hours)}

    # ------------------------------------------------------------------ anomaly detector
    log("[5/6] Unsupervised anomaly detector (IsolationForest on healthy windows) ...")
    healthy = tr[(df.iloc[tr]["health"] > 0.97).values]
    anomaly = IsolationForest(n_estimators=250, contamination="auto", random_state=cfg.seed)
    anomaly.fit(X[healthy])
    healthy_scores = -anomaly.score_samples(X[healthy])
    lo, hi = float(np.percentile(healthy_scores, 50)), float(np.percentile(healthy_scores, 99.5))
    te_scores = -anomaly.score_samples(X[te])
    is_degraded = (df.iloc[te]["health"] < 0.6).values
    metrics["anomaly"] = {
        "healthy_windows": int(len(healthy)),
        "score_p50": round(lo, 4), "score_p995": round(hi, 4),
        "test_roc_auc_degraded_vs_rest": round(float(roc_auc_score(is_degraded, te_scores)), 4)
        if is_degraded.any() and (~is_degraded).any() else None,
    }

    version = datetime.now(timezone.utc).strftime("v%Y%m%d-%H%M%S")
    bundle = {
        "version": version,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "feature_names": FEATURE_NAMES,
        "failure_model": failure_model,
        "fault_model": fault_model,
        "rul_model": rul_model,
        "anomaly_model": anomaly,
        "anomaly_calibration": {"p50": lo, "p995": hi},
        "config": {"window": cfg.window, "horizon_hours": cfg.horizon_hours, "rul_cap_hours": cfg.rul_cap_hours},
        "data_source": "synthetic-physics",
    }
    joblib.dump(bundle, out_dir / "predictive_model.joblib", compress=3)

    # ------------------------------------------------------------------ deep learning
    if with_dl:
        log("[6/6] Deep learning multi-task model (PyTorch 1D-CNN + GRU) ...")
        try:
            from intellimaintain.ml.deep import train_deep_model

            dl_metrics = train_deep_model(df, seqs, tr, va, te, cfg, out_dir, log=log)
            metrics["deep_learning"] = dl_metrics
        except ImportError as exc:
            log(f"      skipped: PyTorch not available ({exc})")
            metrics["deep_learning"] = {"status": "skipped", "reason": str(exc)}
    else:
        log("[6/6] Deep learning model skipped (pass --dl to train it)")

    metrics["version"] = version
    metrics["trained_at"] = bundle["trained_at"]
    metrics["training_seconds"] = round(time.time() - t0, 1)
    (out_dir / "predictive_metrics.json").write_text(json.dumps(metrics, indent=2))
    log(f"Saved {out_dir / 'predictive_model.joblib'} ({version}) in {metrics['training_seconds']} s")
    return metrics


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trajectories", type=int, default=700)
    ap.add_argument("--snapshots", type=int, default=36)
    ap.add_argument("--dl", action="store_true", help="also train the PyTorch deep-learning model")
    ap.add_argument("--quick", action="store_true", help="small dataset for smoke tests")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    s = get_settings()
    cfg = DatasetConfig(
        trajectories=120 if args.quick else args.trajectories,
        snapshots_per_trajectory=12 if args.quick else args.snapshots,
        window=s.feature_window,
        horizon_hours=s.failure_horizon_hours,
        rul_cap_hours=s.rul_cap_hours,
        seed=args.seed,
    )
    train(cfg, s.models_dir, with_dl=args.dl)


if __name__ == "__main__":
    main()
