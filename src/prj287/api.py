"""Thin FastAPI wrapper exposing the PRJ-287 scheduler, forecast preview, and persisted artifacts."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from prj287.config import ARTIFACTS_DIR, PROJECT_ROOT, load_objective_weights
from prj287.forecast import fit_and_forecast_demand
from prj287.instance_gen import ensure_default_fixtures, get_instance
from prj287.learned_selector import META_FILE, load_learned_selector
from prj287.models import DiagnosticsPayload, ExperimentRequest, ExperimentResult
from prj287.runner import (
    list_saved_runs,
    load_run_diagnostics,
    load_run_result,
    run_experiment,
)

app = FastAPI(
    title="PRJ-287 — Railway Freight Rake Scheduling MVP API",
    version="1.0.0",
    description=(
        "Synthetic-data research demonstrator API for learning-augmented railway freight "
        "rake scheduling (ALNS + OR-Tools CP-SAT + independent whole-schedule validation)."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> Dict[str, str]:
    ensure_default_fixtures()
    return {"status": "ok", "schema_version": "1.0"}


@app.get("/api/meta")
def get_meta() -> Dict[str, Any]:
    ensure_default_fixtures()
    weights = load_objective_weights()
    _, learned_info = load_learned_selector(allow_experimental=True)
    learned_meta = None
    if META_FILE.exists():
        with META_FILE.open("r", encoding="utf-8") as fh:
            learned_meta = json.load(fh)
    return {
        "schema_version": "1.0",
        "instances": [
            {
                "instance_id": "demo-small",
                "label": "demo-small (9 stations, 7 rakes, 18 demands, 36h)",
                "default": True,
            },
            {
                "instance_id": "demo-medium",
                "label": "demo-medium (10 stations, 8 rakes, 22 demands, 36h)",
                "default": False,
            },
            {
                "instance_id": "tiny-exact",
                "label": "tiny-exact (4 stations, 2 rakes, 3 demands, 24h — hand-checkable)",
                "default": False,
            },
        ],
        "scenarios": [
            {"id": "low", "label": "Low Demand (P10)"},
            {"id": "base", "label": "Base / Expected Demand (P50)"},
            {"id": "high", "label": "High Demand (P90)"},
            {"id": "disrupted", "label": "Disrupted Corridor (Base + Central Hub Delay)"},
        ],
        "modes": [
            {"id": "classical", "label": "Classical ALNS + CP-SAT"},
            {"id": "learned", "label": "Learned Contextual Selector + ALNS + CP-SAT"},
        ],
        "objective_weights": weights.raw_config,
        "learned_selector": learned_info,
        "learned_selector_meta": learned_meta,
    }


@app.get("/api/forecast/preview")
def forecast_preview(
    instance_id: str = Query("demo-small"),
    scenario: str = Query("base"),
    seed: int = Query(42),
) -> Dict[str, Any]:
    try:
        base_inst = get_instance(instance_id, seed=seed)
        art = fit_and_forecast_demand(
            base_demand_level=float(len(base_inst.demands)),
            scenario=scenario,
            seed=seed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    val_series = [
        {
            "period": int(row["period"]),
            "actual": float(row["demand_count"]),
            "p10": float(row["p10"]),
            "p50": float(row["p50"]),
            "p90": float(row["p90"]),
        }
        for _, row in art.validation_df.iterrows()
    ]
    return {
        "summary": art.summary.model_dump(),
        "validation_series": val_series,
    }


@app.post("/api/experiments/run", response_model=ExperimentResult)
def api_run_experiment(req: ExperimentRequest) -> ExperimentResult:
    try:
        result, _ = run_experiment(req, persist=True)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Experiment execution failed: {exc}")


@app.get("/api/experiments")
def api_list_experiments() -> List[Dict[str, Any]]:
    return list_saved_runs()


@app.get("/api/experiments/{run_id}", response_model=ExperimentResult)
def api_get_experiment(run_id: str) -> ExperimentResult:
    res = load_run_result(run_id)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    return res


@app.get("/api/experiments/{run_id}/diagnostics", response_model=DiagnosticsPayload)
def api_get_diagnostics(run_id: str) -> DiagnosticsPayload:
    diag = load_run_diagnostics(run_id)
    if diag is None:
        raise HTTPException(status_code=404, detail=f"Diagnostics for run '{run_id}' not found.")
    return diag


@app.get("/api/experiments/{run_id}/export.csv", response_class=PlainTextResponse)
def api_export_schedule_csv(run_id: str) -> PlainTextResponse:
    res = load_run_result(run_id)
    if res is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["run_id", "rake_id", "kind", "origin", "destination", "start_hour", "end_hour", "demand_id"]
    )
    for rs in res.schedule:
        for op in rs.operations:
            writer.writerow(
                [
                    res.run_id,
                    op.rake_id,
                    op.kind.value,
                    op.origin,
                    op.destination,
                    op.start_hour,
                    op.end_hour,
                    op.demand_id or "",
                ]
            )
    return PlainTextResponse(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{run_id}_schedule.csv"'},
    )


@app.get("/api/benchmarks/latest")
def api_get_latest_benchmark() -> Dict[str, Any]:
    path = ARTIFACTS_DIR / "benchmark_summary.json"
    if not path.exists():
        return {"available": False, "summary": None}
    with path.open("r", encoding="utf-8") as fh:
        return {"available": True, "summary": json.load(fh)}


# Serve built frontend bundle when available (production/demo mode)
_DIST_DIR: Path = PROJECT_ROOT / "frontend" / "dist"
if _DIST_DIR.exists() and (_DIST_DIR / "index.html").exists():
    app.mount("/", StaticFiles(directory=str(_DIST_DIR), html=True), name="frontend")
