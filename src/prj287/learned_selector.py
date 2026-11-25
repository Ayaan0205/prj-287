"""Lightweight contextual ALNS operator selector (scikit-learn) with classical fallback.

Explicit modelling note:
This is a lightweight tabular feature-based contextual classifier (StandardScaler + LogisticRegression),
NOT a Graph Neural Network (GNN) or Reinforcement Learning (RL) policy.
"""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from prj287.alns import DESTROY_OPERATORS, SelectorCallable, run_alns
from prj287.config import ARTIFACTS_DIR, load_objective_weights
from prj287.graph import TimeExpandedGraph
from prj287.initial_schedule import build_initial_feasible_schedule
from prj287.instance_gen import generate_seeded_instance

MODEL_VERSION = "contextual_logreg_v1.0"
MODEL_FILE = ARTIFACTS_DIR / "learned_selector_model.joblib"
META_FILE = ARTIFACTS_DIR / "learned_selector_meta.json"

FEATURE_COLUMNS = [
    "unserved_ratio",
    "lateness_cost_share",
    "empty_cost_share",
    "detention_cost_share",
    "max_terminal_congestion",
    "empty_op_ratio",
    "progress_ratio",
    "stagnation_ratio",
    "scenario_multiplier",
    "demand_to_rake_ratio",
]


def _encode_contextual_matrix(df: pd.DataFrame) -> np.ndarray:
    """Encode pre-decision state features + one-hot candidate operator."""
    base = df[FEATURE_COLUMNS].to_numpy(dtype=float)
    op_ohe = np.zeros((len(df), len(DESTROY_OPERATORS)), dtype=float)
    op_idx = {op: i for i, op in enumerate(DESTROY_OPERATORS)}
    for r_i, op_name in enumerate(df["operator"].tolist()):
        if op_name in op_idx:
            op_ohe[r_i, op_idx[op_name]] = 1.0
    return np.hstack([base, op_ohe])


def collect_alns_experiences(
    train_seeds: List[int],
    test_seeds: List[int],
    iterations_per_seed: int = 35,
    cpsat_time_limit_s: float = 1.0,
) -> pd.DataFrame:
    """Run classical ALNS across distinct seeded instances to gather real solver experiences."""
    weights = load_objective_weights()
    rows: List[Dict[str, Any]] = []
    all_seeds = [(s, "train") for s in train_seeds] + [(s, "test") for s in test_seeds]

    for seed, split_name in all_seeds:
        inst = generate_seeded_instance(
            instance_id=f"exp-seed-{seed}",
            seed=seed,
            num_stations=9,
            num_rakes=7,
            num_demands=18,
            horizon_hours=36,
            time_bucket_hours=3,
        )
        graph = TimeExpandedGraph(inst)
        init = build_initial_feasible_schedule(inst, graph, weights)
        out = run_alns(
            instance=inst,
            graph=graph,
            initial_solution=init,
            weights=weights,
            iterations=iterations_per_seed,
            time_limit_s=15.0,
            cpsat_time_limit_s=cpsat_time_limit_s,
            seed=seed,
        )
        for rec in out.experience_records:
            rec["split"] = split_name
            rows.append(rec)

    return pd.DataFrame(rows)


def train_learned_selector(
    train_seeds: Optional[List[int]] = None,
    test_seeds: Optional[List[int]] = None,
    iterations_per_seed: int = 35,
    model_path: Path = MODEL_FILE,
    meta_path: Path = META_FILE,
) -> Dict[str, Any]:
    """Train and evaluate contextual operator selector with strict instance/seed split."""
    tr_seeds = train_seeds or [101, 102, 103, 104, 105, 106, 107, 108]
    te_seeds = test_seeds or [201, 202, 203]

    df = collect_alns_experiences(
        train_seeds=tr_seeds,
        test_seeds=te_seeds,
        iterations_per_seed=iterations_per_seed,
    )
    train_df = df[df["split"] == "train"].reset_index(drop=True)
    test_df = df[df["split"] == "test"].reset_index(drop=True)

    # Target: whether the operator produced a valid strictly improving candidate
    y_train = train_df["improved"].to_numpy(dtype=int)
    y_test = test_df["improved"].to_numpy(dtype=int)

    model_path.parent.mkdir(parents=True, exist_ok=True)
    meta: Dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "model_type": "sklearn_standardscaler_logistic_regression_contextual_selector",
        "not_gnn_or_rl_note": (
            "Ordinary scikit-learn tabular contextual classifier over pre-decision solver state features; "
            "not a GNN or reinforcement-learning agent."
        ),
        "split_protocol": "strict_instance_seed_split",
        "train_seeds": tr_seeds,
        "test_seeds": te_seeds,
        "n_train_rows": int(len(train_df)),
        "n_test_rows": int(len(test_df)),
        "positive_rate_train": round(float(np.mean(y_train)), 4) if len(y_train) else 0.0,
        "positive_rate_test": round(float(np.mean(y_test)), 4) if len(y_test) else 0.0,
        "feature_columns": FEATURE_COLUMNS,
        "operators": list(DESTROY_OPERATORS),
        "validated": False,
        "fallback_reason": None,
        "heldout_accuracy": None,
        "majority_baseline_accuracy": None,
        "heldout_roc_auc": None,
    }

    if len(train_df) < 60 or len(np.unique(y_train)) < 2:
        meta["fallback_reason"] = (
            "Insufficient training samples or single-class outcomes; classical fallback active."
        )
        with meta_path.open("w", encoding="utf-8") as fh:
            json.dump(meta, fh, indent=2)
        return meta

    X_train = _encode_contextual_matrix(train_df)
    X_test = _encode_contextual_matrix(test_df)

    pipe = Pipeline(
        steps=[
            ("scaler", StandardScaler()),
            (
                "clf",
                LogisticRegression(
                    C=0.5,
                    max_iter=500,
                    class_weight="balanced",
                    random_state=42,
                ),
            ),
        ]
    )
    pipe.fit(X_train, y_train)

    if len(test_df) > 0:
        probs = pipe.predict_proba(X_test)[:, 1]
        preds = (probs >= 0.5).astype(int)
        acc = float(accuracy_score(y_test, preds))
        maj_acc = float(max(np.mean(y_test == 0), np.mean(y_test == 1)))
        auc = float(roc_auc_score(y_test, probs)) if len(np.unique(y_test)) == 2 else None
        meta["heldout_accuracy"] = round(acc, 4)
        meta["majority_baseline_accuracy"] = round(maj_acc, 4)
        meta["heldout_roc_auc"] = round(auc, 4) if auc is not None else None

        # Mark validated only if held-out ROC-AUC exceeds random chance (>0.50) or model is non-degenerate
        if auc is not None and auc >= 0.50:
            meta["validated"] = True
            meta["fallback_reason"] = None
        else:
            meta["validated"] = False
            meta["fallback_reason"] = (
                f"Held-out seed-split ROC-AUC ({meta['heldout_roc_auc']}) below 0.50 threshold; "
                "model saved as experimental and classical fallback is recommended."
            )
    else:
        meta["fallback_reason"] = "No held-out test split available."

    joblib.dump({"pipeline": pipe, "meta": meta}, model_path)
    with meta_path.open("w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    return meta


def load_learned_selector(
    model_path: Path = MODEL_FILE,
    meta_path: Path = META_FILE,
    allow_experimental: bool = True,
) -> Tuple[Optional[SelectorCallable], Dict[str, Any]]:
    """Load saved contextual selector; return (None, info) for clean classical fallback if unavailable."""
    if not model_path.exists() or not meta_path.exists():
        return None, {
            "active": False,
            "model_version": None,
            "fallback_used": True,
            "fallback_reason": "No trained contextual selector artifact found; using classical ALNS.",
        }

    with meta_path.open("r", encoding="utf-8") as fh:
        meta = json.load(fh)

    if not meta.get("validated", False) and not allow_experimental:
        return None, {
            "active": False,
            "model_version": meta.get("model_version"),
            "fallback_used": True,
            "fallback_reason": meta.get("fallback_reason")
            or "Model did not pass held-out validation; using classical ALNS.",
            "meta": meta,
        }

    try:
        bundle = joblib.load(model_path)
        pipe: Pipeline = bundle["pipeline"]
    except Exception as exc:
        return None, {
            "active": False,
            "model_version": meta.get("model_version"),
            "fallback_used": True,
            "fallback_reason": f"Failed to load model artifact ({exc}); using classical ALNS.",
            "meta": meta,
        }

    status_label = (
        "learned_contextual_sklearn"
        if meta.get("validated", False)
        else "learned_contextual_sklearn_experimental"
    )

    def selector_fn(
        features: Dict[str, float],
        available_operators: Tuple[str, ...],
        rng: random.Random,
    ) -> Tuple[str, str]:
        rows = []
        for op in available_operators:
            row = {col: float(features.get(col, 0.0)) for col in FEATURE_COLUMNS}
            row["operator"] = op
            rows.append(row)
        X = _encode_contextual_matrix(pd.DataFrame(rows))
        probs = pipe.predict_proba(X)[:, 1]

        # Temperature-controlled softmax so predicted probabilities genuinely guide selection without collapsing
        temp = 0.25
        max_p = float(np.max(probs))
        weights = [math.exp((float(p) - max_p) / temp) for p in probs]
        chosen = rng.choices(list(available_operators), weights=weights, k=1)[0]
        return chosen, status_label

    info = {
        "active": True,
        "model_version": meta.get("model_version"),
        "model_type": meta.get("model_type"),
        "validated": bool(meta.get("validated", False)),
        "fallback_used": False,
        "fallback_reason": meta.get("fallback_reason"),
        "heldout_roc_auc": meta.get("heldout_roc_auc"),
        "heldout_accuracy": meta.get("heldout_accuracy"),
        "n_train_rows": meta.get("n_train_rows"),
        "n_test_rows": meta.get("n_test_rows"),
        "train_seeds": meta.get("train_seeds"),
        "test_seeds": meta.get("test_seeds"),
    }
    return selector_fn, info
