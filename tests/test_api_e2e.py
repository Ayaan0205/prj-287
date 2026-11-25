"""End-to-end API contract tests verifying schema v1.0, persistence, diagnostics, and forecast preview."""

from __future__ import annotations

from fastapi.testclient import TestClient

from prj287.api import app

client = TestClient(app)


def test_api_health_meta_and_forecast_preview():
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["schema_version"] == "1.0"

    r_meta = client.get("/api/meta")
    assert r_meta.status_code == 200
    meta = r_meta.json()
    assert "objective_weights" in meta
    assert len(meta["instances"]) >= 2

    r_fc = client.get("/api/forecast/preview?instance_id=demo-small&scenario=base&seed=42")
    assert r_fc.status_code == 200
    fc = r_fc.json()
    s = fc["summary"]
    assert s["p10_total_demands"] <= s["p50_total_demands"] <= s["p90_total_demands"]
    assert len(fc["validation_series"]) > 0


def test_api_run_reload_diagnostics_and_csv_export():
    payload = {
        "instance_id": "demo-small",
        "seed": 42,
        "scenario": "base",
        "mode": "classical",
        "iterations": 15,
        "time_limit_s": 10.0,
        "cpsat_time_limit_s": 1.0,
    }
    r_run = client.post("/api/experiments/run", json=payload)
    assert r_run.status_code == 200
    res = r_run.json()

    # Check schema_version 1.0 fields
    assert res["schema_version"] == "1.0"
    assert res["status"] == "COMPLETED"
    assert res["feasibility"]["valid"] is True
    assert res["metrics"]["total_demands"] > 0
    assert res["metrics"]["demands_served"] > 0
    assert res["best_cost"] <= res["initial_cost"]
    assert len(res["schedule"]) > 0

    run_id = res["run_id"]

    # Reload exact serialized run via GET
    r_get = client.get(f"/api/experiments/{run_id}")
    assert r_get.status_code == 200
    assert r_get.json()["best_cost"] == res["best_cost"]
    assert r_get.json()["schedule"] == res["schedule"]

    # Fetch diagnostics payload
    r_diag = client.get(f"/api/experiments/{run_id}/diagnostics")
    assert r_diag.status_code == 200
    diag = r_diag.json()
    assert diag["run_id"] == run_id
    assert len(diag["iterations"]) == 15
    assert diag["feasibility_report"]["valid"] is True

    # Verify CSV export
    r_csv = client.get(f"/api/experiments/{run_id}/export.csv")
    assert r_csv.status_code == 200
    assert "rake_id,kind,origin,destination" in r_csv.text

    # Verify run appears in run list
    r_list = client.get("/api/experiments")
    assert r_list.status_code == 200
    assert any(item["run_id"] == run_id for item in r_list.json())


def test_api_learned_mode_executes_and_validates():
    payload = {
        "instance_id": "demo-small",
        "seed": 42,
        "scenario": "base",
        "mode": "learned",
        "iterations": 12,
        "time_limit_s": 10.0,
        "cpsat_time_limit_s": 1.0,
    }
    r_run = client.post("/api/experiments/run", json=payload)
    assert r_run.status_code == 200
    res = r_run.json()
    assert res["feasibility"]["valid"] is True
    assert res["learned_selector_info"] is not None
    assert res["method"] in ("learned_alns_cp_sat", "classical_alns_cp_sat_fallback")


def test_api_serves_built_ui_and_benchmark_summary():
    r_ui = client.get("/")
    assert r_ui.status_code == 200
    assert "Railway Freight Rake Scheduling" in r_ui.text

    r_bench = client.get("/api/benchmarks/latest")
    assert r_bench.status_code == 200
    body = r_bench.json()
    assert body["available"] is True
    assert len(body["summary"]["aggregates"]) >= 2

