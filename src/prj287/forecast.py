"""Lightweight calibrated P10/P50/P90 synthetic demand forecasting and scenario linkage."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor

from prj287.graph import TimeExpandedGraph
from prj287.instance_gen import apply_disruption_to_instance
from prj287.models import Demand, ForecastSummary, RailwayInstance

QUANTILES = (0.10, 0.50, 0.90)


@dataclass
class ForecastArtifacts:
    summary: ForecastSummary
    history_df: pd.DataFrame
    validation_df: pd.DataFrame


def pinball_loss(y_true: np.ndarray, y_pred: np.ndarray, quantile: float) -> float:
    diff = y_true - y_pred
    loss = np.maximum(quantile * diff, (quantile - 1.0) * diff)
    return float(np.mean(loss))


def generate_synthetic_demand_history(
    base_demand_level: float,
    num_periods: int = 120,
    seed: int = 42,
) -> pd.DataFrame:
    """Generate synthetic historical 36h demand counts with declared trend, seasonality, and noise."""
    rng = np.random.default_rng(seed)
    periods = np.arange(num_periods)

    # Declared deterministic structure + stochastic heteroscedastic noise
    trend = 0.015 * periods
    weekly_cycle = 1.8 * np.sin(2.0 * np.pi * periods / 7.0)
    biweekly_wave = 0.9 * np.cos(2.0 * np.pi * periods / 14.0)
    corridor_index = rng.normal(0.0, 1.0, size=num_periods)
    # Autoregressive corridor activity known prior to next period
    for i in range(1, num_periods):
        corridor_index[i] = 0.55 * corridor_index[i - 1] + 0.45 * corridor_index[i]

    noise_scale = 1.6 + 0.45 * np.abs(np.sin(2.0 * np.pi * periods / 7.0))
    noise = rng.normal(0.0, noise_scale)

    raw_demand = base_demand_level + trend + weekly_cycle + biweekly_wave + 1.1 * corridor_index + noise
    demand_count = np.clip(np.round(raw_demand), 6, 40).astype(float)

    df = pd.DataFrame(
        {
            "period": periods,
            "demand_count": demand_count,
            "sin_week": np.sin(2.0 * np.pi * periods / 7.0),
            "cos_week": np.cos(2.0 * np.pi * periods / 7.0),
            "sin_biweek": np.sin(2.0 * np.pi * periods / 14.0),
            "corridor_index_lag1": np.roll(corridor_index, 1),
        }
    )
    # Strictly causal lagged features (zero future leakage)
    df["lag_1"] = df["demand_count"].shift(1)
    df["lag_2"] = df["demand_count"].shift(2)
    df["rolling_mean_4"] = df["demand_count"].shift(1).rolling(4).mean()
    df["rolling_std_4"] = df["demand_count"].shift(1).rolling(4).std().fillna(1.0)
    df = df.dropna().reset_index(drop=True)
    return df


def fit_and_forecast_demand(
    base_demand_level: float,
    scenario: str = "base",
    seed: int = 42,
    num_periods: int = 120,
) -> ForecastArtifacts:
    """Fit lightweight P10/P50/P90 quantile models with strict chronological train/val split."""
    df = generate_synthetic_demand_history(
        base_demand_level=base_demand_level,
        num_periods=num_periods,
        seed=seed,
    )
    feature_cols = [
        "period",
        "sin_week",
        "cos_week",
        "sin_biweek",
        "corridor_index_lag1",
        "lag_1",
        "lag_2",
        "rolling_mean_4",
        "rolling_std_4",
    ]

    # Strict chronological 80/20 split (no shuffling across time)
    split_idx = int(len(df) * 0.80)
    train_df = df.iloc[:split_idx].copy()
    val_df = df.iloc[split_idx:].copy()

    X_train = train_df[feature_cols].to_numpy()
    y_train = train_df["demand_count"].to_numpy()
    X_val = val_df[feature_cols].to_numpy()
    y_val = val_df["demand_count"].to_numpy()

    models: Dict[float, GradientBoostingRegressor] = {}
    val_preds_raw: Dict[float, np.ndarray] = {}

    for q in QUANTILES:
        gbr = GradientBoostingRegressor(
            loss="quantile",
            alpha=q,
            n_estimators=60,
            max_depth=3,
            learning_rate=0.06,
            random_state=seed,
        )
        gbr.fit(X_train, y_train)
        models[q] = gbr
        val_preds_raw[q] = gbr.predict(X_val)

    # Enforce monotonic quantile ordering P10 <= P50 <= P90 pointwise
    val_stack = np.vstack([val_preds_raw[0.10], val_preds_raw[0.50], val_preds_raw[0.90]])
    val_sorted = np.sort(val_stack, axis=0)
    val_p10, val_p50, val_p90 = val_sorted[0], val_sorted[1], val_sorted[2]

    val_df["p10"] = np.round(val_p10, 3)
    val_df["p50"] = np.round(val_p50, 3)
    val_df["p90"] = np.round(val_p90, 3)

    heldout_pinball = {
        "p10": round(pinball_loss(y_val, val_p10, 0.10), 4),
        "p50": round(pinball_loss(y_val, val_p50, 0.50), 4),
        "p90": round(pinball_loss(y_val, val_p90, 0.90), 4),
    }
    coverage = float(np.mean((y_val >= val_p10) & (y_val <= val_p90)))

    # Next-period forecast feature vector built strictly from known history
    last_row = df.iloc[-1]
    next_period = float(last_row["period"] + 1)
    recent_4 = df["demand_count"].iloc[-4:].to_numpy()
    X_next = np.array(
        [
            [
                next_period,
                math.sin(2.0 * math.pi * next_period / 7.0),
                math.cos(2.0 * math.pi * next_period / 7.0),
                math.sin(2.0 * math.pi * next_period / 14.0),
                float(last_row["corridor_index_lag1"]),
                float(df["demand_count"].iloc[-1]),
                float(df["demand_count"].iloc[-2]),
                float(np.mean(recent_4)),
                float(np.std(recent_4, ddof=1)) if len(recent_4) > 1 else 1.0,
            ]
        ]
    )
    next_raw = sorted(float(models[q].predict(X_next)[0]) for q in QUANTILES)
    p10_next, p50_next, p90_next = [max(1.0, round(v, 2)) for v in next_raw]

    if scenario == "low":
        mult = round(p10_next / max(1.0, p50_next), 4)
        opt_label = "scenario_conditioned_low_p10"
    elif scenario == "high":
        mult = round(p90_next / max(1.0, p50_next), 4)
        opt_label = "scenario_conditioned_high_p90"
    elif scenario == "disrupted":
        mult = 1.0
        opt_label = "point_forecast_based_with_corridor_disruption"
    else:
        mult = 1.0
        opt_label = "point_forecast_based_p50"

    summary = ForecastSummary(
        scenario=scenario,
        optimization_label=opt_label,
        p10_total_demands=p10_next,
        p50_total_demands=p50_next,
        p90_total_demands=p90_next,
        heldout_pinball_loss=heldout_pinball,
        heldout_interval_coverage_p10_p90=round(coverage, 4),
        train_periods=len(train_df),
        val_periods=len(val_df),
        scenario_demand_multiplier=mult,
        scenario_demands_count=int(round(base_demand_level * mult)),
    )
    return ForecastArtifacts(summary=summary, history_df=df, validation_df=val_df)


def apply_scenario_to_instance(
    base_instance: RailwayInstance,
    scenario: str,
    seed: int = 42,
) -> Tuple[RailwayInstance, ForecastArtifacts]:
    """Link calibrated P10/P50/P90 forecast directly to scheduling demand scenarios."""
    if scenario not in ("low", "base", "high", "disrupted"):
        raise ValueError(f"Unsupported scenario '{scenario}'. Choose from low, base, high, disrupted.")

    forecast_art = fit_and_forecast_demand(
        base_demand_level=float(len(base_instance.demands)),
        scenario=scenario,
        seed=seed,
    )
    inst = base_instance.model_copy(deep=True)

    if scenario == "disrupted":
        inst = apply_disruption_to_instance(inst)
        forecast_art.summary.scenario_demands_count = len(inst.demands)
        return inst, forecast_art

    if scenario == "base":
        forecast_art.summary.scenario_demands_count = len(inst.demands)
        return inst, forecast_art

    base_n = len(base_instance.demands)
    target_n = max(2, int(round(base_n * forecast_art.summary.scenario_demand_multiplier)))

    if scenario == "low":
        # Keep highest-priority and earliest demands; guarantee strictly fewer demands than base when base_n > 3
        target_n = min(target_n, max(2, base_n - 2)) if base_n > 3 else base_n
        kept = sorted(
            inst.demands,
            key=lambda d: (-d.priority, d.release_hour, d.demand_id),
        )[:target_n]
        inst.demands = sorted(kept, key=lambda d: d.demand_id)
    elif scenario == "high":
        # Add deterministic extra freight requests scaled by P90/P50 ratio
        target_n = max(target_n, base_n + 2)
        extra_needed = target_n - base_n
        graph = TimeExpandedGraph(inst)
        rng = random.Random(seed + 7919)
        origin_pool = [s.station_id for s in inst.stations if s.role in ("origin_terminal", "hub")]
        dest_pool = [s.station_id for s in inst.stations if s.role in ("destination_terminal", "hub")]
        rake_classes = [r.commodity_class for r in inst.rakes]
        dt = inst.time_bucket_hours

        for k in range(extra_needed):
            cc = rake_classes[(base_n + k) % len(rake_classes)]
            orig, dst, th = inst.stations[0].station_id, inst.stations[-1].station_id, 6
            for _ in range(25):
                cand_o = rng.choice(origin_pool)
                cand_d = rng.choice(dest_pool)
                if cand_o == cand_d:
                    continue
                cand_th = graph.shortest_travel_hours(cand_o, cand_d)
                if cand_th is not None and cand_th <= 9:
                    orig, dst, th = cand_o, cand_d, cand_th
                    break
            s_dur = inst.load_hours + th + inst.unload_hours
            max_rel = max(0, inst.horizon_hours - s_dur - dt)
            rels = list(range(0, max_rel + 1, dt))
            rel_h = rng.choice(rels) if rels else 0
            due_h = min(inst.horizon_hours, rel_h + s_dur + rng.choice([0, dt]))
            inst.demands.append(
                Demand(
                    demand_id=f"D{base_n + k + 1:02d}",
                    origin=orig,
                    destination=dst,
                    quantity=1,
                    release_hour=rel_h,
                    due_hour=due_h,
                    priority=2 if k % 2 == 0 else 1,
                    commodity_class=cc,
                )
            )

    forecast_art.summary.scenario_demands_count = len(inst.demands)
    return inst, forecast_art
