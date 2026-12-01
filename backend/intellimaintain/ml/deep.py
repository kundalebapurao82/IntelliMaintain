"""Deep-learning multi-task model (PyTorch).

Architecture: raw normalised window (30 x 6 channels)
    -> Conv1d(6,32,k5) -> ReLU -> Conv1d(32,32,k3) -> ReLU
    -> GRU(32, hidden 48)  (last hidden state)
    -> concat engineered features (18, standardised)
    -> shared MLP (96) -> three heads:
         failure logit (BCE), RUL / cap (Huber), fault-type logits (CE)
Multi-task learning shares one representation of machine condition across the three
maintenance questions, a common approach in the RUL literature.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import torch
from torch import nn
from sklearn.metrics import accuracy_score, f1_score, mean_absolute_error, mean_squared_error, roc_auc_score

from intellimaintain.ml.features import FEATURE_NAMES, SEQUENCE_CHANNELS
from intellimaintain.ml.physics import FAULT_TYPES


class MultiTaskNet(nn.Module):
    def __init__(self, channels: int, n_features: int, n_classes: int):
        super().__init__()
        self.conv = nn.Sequential(
            nn.Conv1d(channels, 32, kernel_size=5, padding=2), nn.ReLU(),
            nn.Conv1d(32, 32, kernel_size=3, padding=1), nn.ReLU(),
        )
        self.gru = nn.GRU(32, 48, batch_first=True)
        self.shared = nn.Sequential(nn.Linear(48 + n_features, 96), nn.ReLU(), nn.Dropout(0.1))
        self.fail_head = nn.Linear(96, 1)
        self.rul_head = nn.Linear(96, 1)
        self.fault_head = nn.Linear(96, n_classes)

    def forward(self, seq, feats):
        h = self.conv(seq.transpose(1, 2)).transpose(1, 2)
        _, last = self.gru(h)
        z = self.shared(torch.cat([last[-1], feats], dim=1))
        return self.fail_head(z).squeeze(1), torch.sigmoid(self.rul_head(z)).squeeze(1), self.fault_head(z)


def train_deep_model(df, seqs, tr, va, te, cfg, out_dir: Path, epochs: int = 25, log=print) -> dict:
    torch.manual_seed(cfg.seed)
    X = df[FEATURE_NAMES].values.astype(np.float32)
    f_mean, f_std = X[tr].mean(0), X[tr].std(0) + 1e-6
    s_mean, s_std = seqs[tr].reshape(-1, seqs.shape[2]).mean(0), seqs[tr].reshape(-1, seqs.shape[2]).std(0) + 1e-6
    Xn = (X - f_mean) / f_std
    Sn = (seqs - s_mean) / s_std
    y_fail = df["failure_soon"].values.astype(np.float32)
    y_rul = (df["rul_hours"].values / cfg.rul_cap_hours).astype(np.float32)
    classes = FAULT_TYPES
    y_fault = np.array([classes.index(c) for c in df["fault_type"].values], dtype=np.int64)

    def tensors(idx):
        return (torch.from_numpy(Sn[idx]), torch.from_numpy(Xn[idx]), torch.from_numpy(y_fail[idx]),
                torch.from_numpy(y_rul[idx]), torch.from_numpy(y_fault[idx]))

    model = MultiTaskNet(seqs.shape[2], X.shape[1], len(classes))
    opt = torch.optim.AdamW(model.parameters(), lr=2e-3, weight_decay=1e-4)
    bce, huber, ce = nn.BCEWithLogitsLoss(), nn.HuberLoss(delta=0.1), nn.CrossEntropyLoss()
    train_t, val_t = tensors(tr), tensors(va)
    best_state, best_val, n = None, float("inf"), len(tr)

    for epoch in range(epochs):
        model.train()
        perm = torch.randperm(n)
        for i in range(0, n, 256):
            b = perm[i:i + 256]
            fl, rl, fa = model(train_t[0][b], train_t[1][b])
            loss = bce(fl, train_t[2][b]) + 4.0 * huber(rl, train_t[3][b]) + ce(fa, train_t[4][b])
            opt.zero_grad()
            loss.backward()
            opt.step()
        model.eval()
        with torch.no_grad():
            fl, rl, fa = model(val_t[0], val_t[1])
            val_loss = float(bce(fl, val_t[2]) + 4.0 * huber(rl, val_t[3]) + ce(fa, val_t[4]))
        if val_loss < best_val:
            best_val, best_state = val_loss, {k: v.clone() for k, v in model.state_dict().items()}
        if (epoch + 1) % 5 == 0:
            log(f"      epoch {epoch + 1:2d}/{epochs} val_loss={val_loss:.4f}")

    model.load_state_dict(best_state)
    model.eval()
    te_t = tensors(te)
    with torch.no_grad():
        fl, rl, fa = model(te_t[0], te_t[1])
    p_fail = torch.sigmoid(fl).numpy()
    rul_pred = rl.numpy() * cfg.rul_cap_hours
    rul_true = y_rul[te] * cfg.rul_cap_hours
    fault_pred = fa.argmax(1).numpy()
    metrics = {
        "architecture": "Conv1d x2 + GRU(48) + engineered features -> 3 heads",
        "epochs": epochs,
        "failure_risk": {"roc_auc": round(float(roc_auc_score(y_fail[te], p_fail)), 4),
                         "f1": round(float(f1_score(y_fail[te], p_fail >= 0.5)), 4)},
        "rul": {"mae_hours": round(float(mean_absolute_error(rul_true, rul_pred)), 2),
                "rmse_hours": round(float(np.sqrt(mean_squared_error(rul_true, rul_pred))), 2)},
        "fault_type": {"accuracy": round(float(accuracy_score(y_fault[te], fault_pred)), 4),
                       "macro_f1": round(float(f1_score(y_fault[te], fault_pred, average="macro")), 4)},
    }
    torch.save(
        {
            "state_dict": model.state_dict(),
            "channels": seqs.shape[2],
            "n_features": X.shape[1],
            "classes": classes,
            "norm": {"f_mean": f_mean.tolist(), "f_std": f_std.tolist(),
                     "s_mean": s_mean.tolist(), "s_std": s_std.tolist()},
            "window": cfg.window,
            "rul_cap_hours": cfg.rul_cap_hours,
            "sequence_channels": SEQUENCE_CHANNELS,
        },
        out_dir / "predictive_dl.pt",
    )
    log(f"      DL test: AUC={metrics['failure_risk']['roc_auc']} RUL-RMSE={metrics['rul']['rmse_hours']} h "
        f"fault-acc={metrics['fault_type']['accuracy']}")
    (out_dir / "predictive_dl_metrics.json").write_text(json.dumps(metrics, indent=2))
    return metrics


class DeepPredictor:
    """Inference wrapper used by the prediction service when prediction_backend=dl|ensemble."""

    def __init__(self, path: Path):
        ckpt = torch.load(path, map_location="cpu", weights_only=False)
        self.classes = ckpt["classes"]
        self.cap = ckpt["rul_cap_hours"]
        self.window = ckpt["window"]
        n = ckpt["norm"]
        self.f_mean, self.f_std = np.array(n["f_mean"], np.float32), np.array(n["f_std"], np.float32)
        self.s_mean, self.s_std = np.array(n["s_mean"], np.float32), np.array(n["s_std"], np.float32)
        self.model = MultiTaskNet(ckpt["channels"], ckpt["n_features"], len(self.classes))
        self.model.load_state_dict(ckpt["state_dict"])
        self.model.eval()
        torch.set_num_threads(1)

    def predict(self, features: np.ndarray, sequence: np.ndarray) -> dict:
        f = torch.from_numpy(((features - self.f_mean) / self.f_std)[None].astype(np.float32))
        s = torch.from_numpy(((sequence - self.s_mean) / self.s_std)[None].astype(np.float32))
        with torch.no_grad():
            fl, rl, fa = self.model(s, f)
        probs = torch.softmax(fa, dim=1)[0].numpy()
        return {
            "failure_probability": float(torch.sigmoid(fl)[0]),
            "rul_hours": float(rl[0]) * self.cap,
            "fault_probabilities": {c: float(p) for c, p in zip(self.classes, probs)},
        }
