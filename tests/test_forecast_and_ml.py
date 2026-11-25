"""Day 2 verification tests: probabilistic demand forecasting, scenarios, and learned selector."""

from __future__ import annotations

import random

from prj287.alns import DESTROY_OPERATORS
from prj287.forecast import apply_scenario_to_instance, fit_and_forecast_demand
from prj287.instance_gen import get_instance
from prj287.learned_selector import load_learned_selector, train_learned_selector
from prj287.models import ExperimentRequest
from prj287.runner import run_experiment


def test_forecast_monotonicity_chronological_split_and_scenario_linkage():
    base_inst = get_instance("demo-small", seed=42)
    art = fit_and_forecast_demand(base_demand_level=float(len(base_inst.demands)), scenario="base", seed=42)

    # Monotonic next-period quantiles
    assert art.summary.p10_total_demands <= art.summary.p50_total_demands <= art.summary.p90_total_demands
    # Strict chronological split (val periods strictly after train periods)
    assert art.summary.train_periods > 0
    assert art.summary.val_periods > 0
    assert art.validation_df["period"].min() > art.history_df.iloc[art.summary.train_periods - 1]["period"]
    # Pointwise monotonicity across all held-out rows
    assert (art.validation_df["p10"] <= art.validation_df["p50"]).all()
    assert (art.validation_df["p50"] <= art.validation_df["p90"]).all()
    # Held-out calibration metrics present & bounded
    assert all(v >= 0.0 for v in art.summary.heldout_pinball_loss.values())
    assert 0.0 <= art.summary.heldout_interval_coverage_p10_p90 <= 1.0

    # Real scenario linkage: low < base < high demand counts
    low_inst, _ = apply_scenario_to_instance(base_inst, "low", seed=42)
    base_sc_inst, _ = apply_scenario_to_instance(base_inst, "base", seed=42)
    high_inst, _ = apply_scenario_to_instance(base_inst, "high", seed=42)
    dis_inst, _ = apply_scenario_to_instance(base_inst, "disrupted", seed=42)

    assert 0 < len(low_inst.demands) < len(base_sc_inst.demands) < len(high_inst.demands)
    assert len(dis_inst.demands) == len(base_sc_inst.demands)

    # Verify scenarios actually change scheduling outputs
    res_low, _ = run_experiment(
        ExperimentRequest(instance_id="demo-small", seed=42, scenario="low", mode="classical", iterations=10),
        persist=False,
    )
    res_high, _ = run_experiment(
        ExperimentRequest(instance_id="demo-small", seed=42, scenario="high", mode="classical", iterations=10),
        persist=False,
    )
    assert res_low.feasibility.valid and res_high.feasibility.valid
    assert res_low.metrics.total_demands < res_high.metrics.total_demands


def test_learned_selector_training_inference_and_classical_fallback(tmp_path):
    # 1. Verify clean classical fallback when model artifact does not exist
    missing_model = tmp_path / "missing.joblib"
    missing_meta = tmp_path / "missing.json"
    fn_none, info_fb = load_learned_selector(model_path=missing_model, meta_path=missing_meta)
    assert fn_none is None
    assert info_fb["fallback_used"] is True
    assert info_fb["fallback_reason"]

    # 2. Train on small seed-split experience set into tmp_path
    model_p = tmp_path / "sel.joblib"
    meta_p = tmp_path / "sel.json"
    meta = train_learned_selector(
        train_seeds=[101, 102, 103, 104],
        test_seeds=[201, 202],
        iterations_per_seed=20,
        model_path=model_p,
        meta_path=meta_p,
    )
    assert meta["split_protocol"] == "strict_instance_seed_split"
    assert set(meta["train_seeds"]).isdisjoint(set(meta["test_seeds"]))
    assert meta["n_train_rows"] == 80
    assert meta["n_test_rows"] == 40
    assert model_p.exists() and meta_p.exists()

    # 3. Verify loaded selector invokes saved model & returns legal operator
    selector_fn, info_loaded = load_learned_selector(
        model_path=model_p, meta_path=meta_p, allow_experimental=True
    )
    assert selector_fn is not None
    assert info_loaded["active"] is True
    sample_features = {
        "unserved_ratio": 0.22,
        "lateness_cost_share": 0.12,
        "empty_cost_share": 0.15,
        "detention_cost_share": 0.05,
        "max_terminal_congestion": 1.0,
        "empty_op_ratio": 0.2,
        "progress_ratio": 0.3,
        "stagnation_ratio": 0.1,
        "scenario_multiplier": 1.0,
        "demand_to_rake_ratio": 2.57,
    }
    chosen_op, label = selector_fn(sample_features, DESTROY_OPERATORS, random.Random(42))
    assert chosen_op in DESTROY_OPERATORS
    assert "learned_contextual_sklearn" in label
