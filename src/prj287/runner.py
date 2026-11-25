"""End-to-end experiment orchestration, artifact persistence, and fair multi-seed benchmarks."""

from __future__ import annotations

import csv
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from prj287.alns import run_alns
from prj287.config import ARTIFACTS_DIR, load_objective_weights
from prj287.forecast import apply_scenario_to_instance
from prj287.graph import TimeExpandedGraph
from prj287.initial_schedule import build_initial_feasible_schedule
from prj287.instance_gen import get_instance
from prj287.learned_selector import load_learned_selector
from prj287.models import (
    DiagnosticsPayload,
    ExperimentRequest,
    ExperimentResult,
    FeasibilityReport,
    ObjectiveComponents,
    ScheduleMetrics,
    UnservedDemandDetail,
)
from prj287.objective import compute_improvement_pct
from prj287.validator import validate_schedule

RUNS_DIR = ARTIFACTS_DIR / "runs"


def _build_unserved_details(instance, unserved_ids: List[str]) -> List[UnservedDemandDetail]:
    d_map = {d.demand_id: d for d in instance.demands}
    details: List[UnservedDemandDetail] = []
    for did in unserved_ids:
        d = d_map.get(did)
        if d is not None:
            details.append(
                UnservedDemandDetail(
                    demand_id=d.demand_id,
                    origin=d.origin,
                    destination=d.destination,
                    quantity=d.quantity,
                    release_hour=d.release_hour,
                    due_hour=d.due_hour,
                    commodity_class=d.commodity_class,
                )
            )
    return details


def _instance_summary(instance) -> Dict[str, Any]:
    return {
        "instance_id": instance.instance_id,
        "horizon_hours": instance.horizon_hours,
        "time_bucket_hours": instance.time_bucket_hours,
        "num_stations": len(instance.stations),
        "num_sections": len(instance.sections),
        "num_rakes": len(instance.rakes),
        "num_demands": len(instance.demands),
        "discretization_note": instance.discretization_note,
        "assumptions": instance.assumptions,
        "stations": [s.model_dump() for s in instance.stations],
        "sections": [sec.model_dump() for sec in instance.sections],
        "rakes": [r.model_dump() for r in instance.rakes],
        "demands": [d.model_dump() for d in instance.demands],
    }


def run_experiment(
    req: ExperimentRequest,
    artifacts_root: Path = RUNS_DIR,
    persist: bool = True,
) -> Tuple[ExperimentResult, DiagnosticsPayload]:
    """Execute the full verified workflow and persist versioned JSON artifacts."""
    t_total = time.perf_counter()
    run_id = f"{req.instance_id}-{req.scenario}-{req.mode}-s{req.seed}-{uuid.uuid4().hex[:8]}"
    ts_utc = datetime.now(timezone.utc).isoformat()
    weights = load_objective_weights()

    # 1. Load deterministic instance & apply forecast scenario
    base_inst = get_instance(req.instance_id, seed=req.seed)
    inst, forecast_art = apply_scenario_to_instance(base_inst, req.scenario, seed=req.seed)

    # 2. Build time-expanded graph & initial feasible schedule
    graph = TimeExpandedGraph(inst)
    init_sol = build_initial_feasible_schedule(inst, graph, weights)
    init_val = validate_schedule(inst, graph, init_sol)

    diag_rel_path = f"runs/{run_id}/diagnostics.json"

    if not init_val.valid:
        elapsed_ms = round((time.perf_counter() - t_total) * 1000.0, 2)
        result = ExperimentResult(
            schema_version="1.0",
            run_id=run_id,
            timestamp_utc=ts_utc,
            instance_id=req.instance_id,
            seed=req.seed,
            scenario=req.scenario,
            method="classical_alns_cp_sat" if req.mode == "classical" else "learned_alns_cp_sat",
            status="INFEASIBLE_INITIAL",
            failure_reason=f"Initial schedule failed validation: {'; '.join(init_val.violations)}",
            feasibility=init_val,
            objective_components=ObjectiveComponents(),
            metrics=ScheduleMetrics(total_demands=len(inst.demands)),
            schedule=[],
            unserved_demands=_build_unserved_details(inst, [d.demand_id for d in inst.demands]),
            forecast_summary=forecast_art.summary,
            instance_summary=_instance_summary(inst),
            diagnostics_path=diag_rel_path,
            elapsed_ms=elapsed_ms,
        )
        diag = DiagnosticsPayload(
            schema_version="1.0",
            run_id=run_id,
            instance_id=req.instance_id,
            seed=req.seed,
            scenario=req.scenario,
            method=result.method,
            objective_weights=weights.raw_config,
            feasibility_report=init_val,
            operator_counts={},
            cpsat_status_counts={},
            infeasible_or_invalid_candidates=0,
            accepted_candidates=0,
            improvements_count=0,
            total_cpsat_ms=0.0,
            iterations=[],
            logs=[result.failure_reason or "Initial schedule infeasible."],
        )
        if persist:
            _persist_run_artifacts(artifacts_root, run_id, result, diag, req)
        return result, diag

    # 3. Configure operator selection mode (classical vs learned with clean fallback)
    selector_fn = None
    learned_info: Optional[Dict[str, Any]] = None
    method_name = "classical_alns_cp_sat"

    if req.mode == "learned":
        selector_fn, learned_info = load_learned_selector(allow_experimental=True)
        if selector_fn is not None:
            method_name = "learned_alns_cp_sat"
        else:
            method_name = "classical_alns_cp_sat_fallback"

    # 4. Run ALNS + CP-SAT local repair + independent validation
    alns_out = run_alns(
        instance=inst,
        graph=graph,
        initial_solution=init_sol,
        weights=weights,
        iterations=req.iterations,
        time_limit_s=req.time_limit_s,
        cpsat_time_limit_s=req.cpsat_time_limit_s,
        seed=req.seed,
        scenario_multiplier=forecast_art.summary.scenario_demand_multiplier,
        selector_fn=selector_fn,
    )

    elapsed_ms = round((time.perf_counter() - t_total) * 1000.0, 2)
    imp_pct, imp_note = compute_improvement_pct(
        alns_out.initial_eval.total_cost, alns_out.best_eval.total_cost
    )

    result = ExperimentResult(
        schema_version="1.0",
        run_id=run_id,
        timestamp_utc=ts_utc,
        instance_id=req.instance_id,
        seed=req.seed,
        scenario=req.scenario,
        method=method_name,
        status="COMPLETED" if alns_out.best_validation.valid else "FAILED",
        failure_reason=None
        if alns_out.best_validation.valid
        else "; ".join(alns_out.best_validation.violations),
        solution_claim="best_feasible_found",
        feasibility=alns_out.best_validation,
        initial_cost=alns_out.initial_eval.total_cost,
        best_cost=alns_out.best_eval.total_cost,
        improvement_pct=imp_pct,
        improvement_note=imp_note,
        initial_objective_components=alns_out.initial_eval.components,
        objective_components=alns_out.best_eval.components,
        initial_metrics=alns_out.initial_eval.metrics,
        metrics=alns_out.best_eval.metrics,
        schedule=alns_out.best_solution.rakes,
        unserved_demands=_build_unserved_details(inst, alns_out.best_solution.unserved_demands),
        forecast_summary=forecast_art.summary,
        learned_selector_info=learned_info,
        instance_summary=_instance_summary(inst),
        diagnostics_path=diag_rel_path,
        elapsed_ms=elapsed_ms,
    )

    diag = DiagnosticsPayload(
        schema_version="1.0",
        run_id=run_id,
        instance_id=req.instance_id,
        seed=req.seed,
        scenario=req.scenario,
        method=method_name,
        objective_weights=weights.raw_config,
        feasibility_report=alns_out.best_validation,
        operator_counts=alns_out.operator_counts,
        cpsat_status_counts=alns_out.cpsat_status_counts,
        infeasible_or_invalid_candidates=alns_out.infeasible_or_invalid_candidates,
        accepted_candidates=alns_out.accepted_candidates,
        improvements_count=alns_out.improvements_count,
        total_cpsat_ms=alns_out.total_cpsat_ms,
        iterations=alns_out.iterations,
        logs=alns_out.logs,
        learned_selector_info=learned_info,
    )

    if persist:
        _persist_run_artifacts(artifacts_root, run_id, result, diag, req)

    return result, diag


def _persist_run_artifacts(
    artifacts_root: Path,
    run_id: str,
    result: ExperimentResult,
    diag: DiagnosticsPayload,
    req: ExperimentRequest,
) -> None:
    run_dir = artifacts_root / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    with (run_dir / "config.json").open("w", encoding="utf-8") as fh:
        json.dump(req.model_dump(), fh, indent=2)
    with (run_dir / "result.json").open("w", encoding="utf-8") as fh:
        json.dump(result.model_dump(), fh, indent=2)
    with (run_dir / "diagnostics.json").open("w", encoding="utf-8") as fh:
        json.dump(diag.model_dump(), fh, indent=2)


def load_run_result(run_id: str, artifacts_root: Path = RUNS_DIR) -> Optional[ExperimentResult]:
    path = artifacts_root / run_id / "result.json"
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as fh:
        return ExperimentResult.model_validate(json.load(fh))


def load_run_diagnostics(
    run_id: str, artifacts_root: Path = RUNS_DIR
) -> Optional[DiagnosticsPayload]:
    path = artifacts_root / run_id / "diagnostics.json"
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as fh:
        return DiagnosticsPayload.model_validate(json.load(fh))


def list_saved_runs(artifacts_root: Path = RUNS_DIR) -> List[Dict[str, Any]]:
    if not artifacts_root.exists():
        return []
    summaries: List[Dict[str, Any]] = []
    for run_dir in sorted(artifacts_root.iterdir(), reverse=True):
        res_path = run_dir / "result.json"
        if not res_path.exists():
            continue
        try:
            with res_path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            summaries.append(
                {
                    "run_id": data["run_id"],
                    "timestamp_utc": data["timestamp_utc"],
                    "instance_id": data["instance_id"],
                    "seed": data["seed"],
                    "scenario": data["scenario"],
                    "method": data["method"],
                    "status": data["status"],
                    "valid": data["feasibility"]["valid"],
                    "initial_cost": data["initial_cost"],
                    "best_cost": data["best_cost"],
                    "improvement_pct": data["improvement_pct"],
                    "demands_served": data["metrics"]["demands_served"],
                    "total_demands": data["metrics"]["total_demands"],
                    "elapsed_ms": data["elapsed_ms"],
                }
            )
        except Exception:
            continue
    summaries.sort(key=lambda r: r["timestamp_utc"], reverse=True)
    return summaries


def run_multiseed_benchmark(
    instance_id: str = "demo-small",
    seeds: Optional[List[int]] = None,
    scenarios: Optional[List[str]] = None,
    iterations: int = 50,
    time_limit_s: float = 15.0,
    cpsat_time_limit_s: float = 1.5,
    output_dir: Path = ARTIFACTS_DIR,
) -> Dict[str, Any]:
    """Run fair multi-seed comparison (Initial vs Classical ALNS vs Learned ALNS) and save JSON+CSV."""
    use_seeds = seeds or [42, 7, 19, 31, 55]
    use_scenarios = scenarios or ["base", "low", "high"]
    modes = ["classical", "learned"]

    rows: List[Dict[str, Any]] = []
    for sc in use_scenarios:
        for seed in use_seeds:
            for mode in modes:
                req = ExperimentRequest(
                    instance_id=instance_id,
                    seed=seed,
                    scenario=sc,
                    mode=mode,
                    iterations=iterations,
                    time_limit_s=time_limit_s,
                    cpsat_time_limit_s=cpsat_time_limit_s,
                )
                res, diag = run_experiment(req, persist=True)
                rows.append(
                    {
                        "run_id": res.run_id,
                        "instance_id": res.instance_id,
                        "scenario": res.scenario,
                        "seed": res.seed,
                        "requested_mode": mode,
                        "method": res.method,
                        "valid": res.feasibility.valid,
                        "initial_cost": res.initial_cost,
                        "best_cost": res.best_cost,
                        "improvement_pct": res.improvement_pct,
                        "demands_served": res.metrics.demands_served,
                        "total_demands": res.metrics.total_demands,
                        "empty_movement_hours": res.metrics.empty_movement,
                        "total_lateness_hours": res.metrics.total_lateness_hours,
                        "total_detention_hours": res.metrics.total_detention_hours,
                        "elapsed_ms": res.elapsed_ms,
                        "total_cpsat_ms": diag.total_cpsat_ms,
                        "infeasible_or_invalid_candidates": diag.infeasible_or_invalid_candidates,
                    }
                )

    # Aggregate mean/min/max per (scenario, requested_mode)
    agg: List[Dict[str, Any]] = []
    for sc in use_scenarios:
        for mode in modes:
            sub = [r for r in rows if r["scenario"] == sc and r["requested_mode"] == mode]
            if not sub:
                continue
            init_costs = [float(r["initial_cost"]) for r in sub if r["initial_cost"] is not None]
            best_costs = [float(r["best_cost"]) for r in sub if r["best_cost"] is not None]
            imps = [float(r["improvement_pct"]) for r in sub if r["improvement_pct"] is not None]
            served = [int(r["demands_served"]) for r in sub if r["demands_served"] is not None]
            agg.append(
                {
                    "scenario": sc,
                    "requested_mode": mode,
                    "methods_executed": sorted({r["method"] for r in sub}),
                    "n_seeds": len(sub),
                    "all_valid": all(r["valid"] for r in sub),
                    "mean_initial_cost": round(sum(init_costs) / len(init_costs), 2) if init_costs else None,
                    "mean_best_cost": round(sum(best_costs) / len(best_costs), 2) if best_costs else None,
                    "min_best_cost": round(min(best_costs), 2) if best_costs else None,
                    "max_best_cost": round(max(best_costs), 2) if best_costs else None,
                    "mean_improvement_pct": round(sum(imps) / len(imps), 2) if imps else None,
                    "mean_demands_served": round(sum(served) / len(served), 2) if served else None,
                }
            )

    summary = {
        "schema_version": "1.0",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "instance_id": instance_id,
        "seeds": use_seeds,
        "scenarios": use_scenarios,
        "iterations": iterations,
        "note": (
            "Fair comparison under identical instance, scenario, initial schedule, objective weights, "
            "seed protocol, and solver budgets. Single-seed values are illustrative; inspect multi-seed means/ranges."
        ),
        "aggregates": agg,
        "runs": rows,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "benchmark_summary.json"
    csv_path = output_dir / "benchmark_summary.csv"
    with json_path.open("w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    if rows:
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)

    return summary
