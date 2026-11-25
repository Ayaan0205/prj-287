"""Day 1 functional verification suite for PRJ-287 core scheduler & validator."""

from __future__ import annotations

import random

from prj287.alns import DESTROY_OPERATORS, run_alns, select_neighbourhood
from prj287.config import load_objective_weights
from prj287.cpsat_repair import RepairResult, repair_neighbourhood_cpsat
from prj287.graph import TimeExpandedGraph
from prj287.initial_schedule import build_initial_feasible_schedule
from prj287.instance_gen import ensure_default_fixtures, get_instance
from prj287.models import Operation, OperationKind, SolverStatus
from prj287.objective import compute_improvement_pct, evaluate_schedule
from prj287.validator import validate_schedule


def test_positive_demand_and_fixtures():
    paths = ensure_default_fixtures()
    assert paths["demo-small"].exists()
    assert paths["tiny-exact"].exists()

    inst = get_instance("demo-small", seed=42)
    assert len(inst.demands) >= 15
    assert 8 <= len(inst.stations) <= 10
    assert 6 <= len(inst.rakes) <= 8
    graph = TimeExpandedGraph(inst)
    assert graph.is_strongly_connected()

    init = build_initial_feasible_schedule(inst, graph)
    val = validate_schedule(inst, graph, init)
    assert val.valid, f"Initial schedule invalid: {val.violations}"
    ev = evaluate_schedule(inst, init)
    assert ev.metrics.total_demands == len(inst.demands)
    assert (ev.metrics.demands_served or 0) > 0


def test_continuity_valid_and_broken_rejected():
    inst = get_instance("tiny-exact")
    graph = TimeExpandedGraph(inst)
    sol = build_initial_feasible_schedule(inst, graph)
    assert validate_schedule(inst, graph, sol).valid

    # Break location continuity (teleportation)
    broken_loc = sol.model_copy(deep=True)
    for rs in broken_loc.rakes:
        if len(rs.operations) >= 2:
            rs.operations[1].origin = "S4" if rs.operations[1].origin != "S4" else "S1"
            break
    rep_loc = validate_schedule(inst, graph, broken_loc)
    assert not rep_loc.valid
    assert any("asset_continuity" in v or "physical_routing" in v for v in rep_loc.violations)

    # Break time continuity (unaccounted time gap)
    broken_gap = sol.model_copy(deep=True)
    for rs in broken_gap.rakes:
        if len(rs.operations) >= 2:
            rs.operations[1].start_hour += 3
            rs.operations[1].end_hour += 3
            break
    rep_gap = validate_schedule(inst, graph, broken_gap)
    assert not rep_gap.valid


def test_conflict_overlap_and_terminal_capacity_rejected():
    inst = get_instance("tiny-exact")
    graph = TimeExpandedGraph(inst)
    sol = build_initial_feasible_schedule(inst, graph)

    # Inject overlapping operations on R1
    overlap_sol = sol.model_copy(deep=True)
    r1 = overlap_sol.rakes[0]
    assert len(r1.operations) >= 2
    r1.operations[1].start_hour = r1.operations[0].start_hour
    rep = validate_schedule(inst, graph, overlap_sol)
    assert not rep.valid
    assert any("resource_exclusivity" in v for v in rep.violations)

    # Enforce terminal capacity = 1 and create 2 simultaneous loads at same station
    tight = inst.model_copy(deep=True)
    tight.stations[0].loading_capacity = 1
    tight.rakes[1].initial_station = "S1"
    tight.demands[1].origin = "S1"
    tight.demands[1].destination = "S2"
    tight.demands[1].release_hour = 0
    g_tight = TimeExpandedGraph(tight)
    # Build an artificially colliding schedule at S1 hour 0
    bad = build_initial_feasible_schedule(tight, g_tight)
    # Force R2 to load at S1 hour 0 as well
    bad.rakes[1].operations = [
        Operation(rake_id="R2", kind=OperationKind.LOAD, origin="S1", destination="S1", start_hour=0, end_hour=3, demand_id="D2"),
        Operation(rake_id="R2", kind=OperationKind.LOADED_MOVE, origin="S1", destination="S2", start_hour=3, end_hour=6, demand_id="D2"),
        Operation(rake_id="R2", kind=OperationKind.UNLOAD, origin="S2", destination="S2", start_hour=6, end_hour=9, demand_id="D2"),
    ]
    bad.unserved_demands = [d for d in bad.unserved_demands if d != "D2"]
    rep_cap = validate_schedule(tight, g_tight, bad)
    assert not rep_cap.valid
    assert any("terminal_loading_capacity" in v for v in rep_cap.violations)


def test_demand_reconciliation_and_no_double_service():
    inst = get_instance("tiny-exact")
    graph = TimeExpandedGraph(inst)
    sol = build_initial_feasible_schedule(inst, graph)

    # Mark a served demand also as unserved
    dup_unserved = sol.model_copy(deep=True)
    dup_unserved.unserved_demands.append("D1")
    rep1 = validate_schedule(inst, graph, dup_unserved)
    assert not rep1.valid
    assert any("demand_allocation" in v for v in rep1.violations)

    # Double-serve D1 on R2 as well
    double_srv = sol.model_copy(deep=True)
    double_srv.rakes[1].operations = [
        Operation(rake_id="R2", kind=OperationKind.EMPTY_MOVE, origin="S3", destination="S1", start_hour=0, end_hour=6, demand_id=None),
        Operation(rake_id="R2", kind=OperationKind.LOAD, origin="S1", destination="S1", start_hour=6, end_hour=9, demand_id="D1"),
        Operation(rake_id="R2", kind=OperationKind.LOADED_MOVE, origin="S1", destination="S2", start_hour=9, end_hour=12, demand_id="D1"),
        Operation(rake_id="R2", kind=OperationKind.UNLOAD, origin="S2", destination="S2", start_hour=12, end_hour=15, demand_id="D1"),
    ]
    double_srv.unserved_demands = ["D2"]
    rep2 = validate_schedule(inst, graph, double_srv)
    assert not rep2.valid
    assert any("split or duplicated" in v for v in rep2.violations)


def test_freeze_integrity_during_cpsat_repair():
    inst = get_instance("demo-small", seed=42)
    graph = TimeExpandedGraph(inst)
    weights = load_objective_weights()
    init = build_initial_feasible_schedule(inst, graph, weights)

    # Pick only 2 editable rakes so remaining rakes are completely frozen
    editable_rakes = {inst.rakes[0].rake_id, inst.rakes[1].rake_id}
    destroyed = set(init.unserved_demands[:3])
    for rs in init.rakes:
        if rs.rake_id in editable_rakes:
            for op in rs.operations:
                if op.demand_id is not None:
                    destroyed.add(op.demand_id)
                    break

    res = repair_neighbourhood_cpsat(
        instance=inst,
        graph=graph,
        current_solution=init,
        destroyed_demands=destroyed,
        editable_rakes=editable_rakes,
        weights=weights,
        time_limit_s=2.0,
        seed=42,
    )
    assert res.status in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE)
    assert res.solution is not None
    val = validate_schedule(inst, graph, res.solution, frozen_operations=res.frozen_operations)
    assert val.valid, f"Frozen repair failed validation: {val.violations}"
    assert "frozen_operations" in val.checked_constraints

    # Verify tampering with a frozen rake fails freeze validation
    tampered = res.solution.model_copy(deep=True)
    for rs in tampered.rakes:
        if rs.rake_id not in editable_rakes and rs.operations:
            rs.operations.pop()
            break
    val_bad = validate_schedule(inst, graph, tampered, frozen_operations=res.frozen_operations)
    assert not val_bad.valid
    assert any("frozen_operations" in v for v in val_bad.violations)


def test_objective_consistency_and_tiny_exact_optimum():
    inst = get_instance("tiny-exact")
    graph = TimeExpandedGraph(inst)
    weights = load_objective_weights()
    init = build_initial_feasible_schedule(inst, graph, weights)
    ev = evaluate_schedule(inst, init, weights)

    comp_sum = (
        (ev.components.unserved or 0.0)
        + (ev.components.lateness or 0.0)
        + (ev.components.empty or 0.0)
        + (ev.components.detention or 0.0)
    )
    assert abs(comp_sum - ev.total_cost) < 1e-6
    assert ev.total_cost == 0.0
    assert ev.metrics.demands_served == 3

    # Verify zero initial cost yields N/A (None), never ZeroDivisionError
    pct, note = compute_improvement_pct(0.0, 0.0)
    assert pct is None
    assert "N/A" in note


def test_no_improvement_reports_zero_pct():
    inst = get_instance("demo-small", seed=42)
    graph = TimeExpandedGraph(inst)
    weights = load_objective_weights()
    init = build_initial_feasible_schedule(inst, graph, weights)
    out = run_alns(inst, graph, init, weights=weights, iterations=0, seed=42)
    assert out.best_eval.total_cost == out.initial_eval.total_cost
    pct, _ = compute_improvement_pct(out.initial_eval.total_cost, out.best_eval.total_cost)
    assert pct == 0.0


def test_repair_failure_never_displaces_incumbent():
    inst = get_instance("demo-small", seed=42)
    graph = TimeExpandedGraph(inst)
    weights = load_objective_weights()
    init = build_initial_feasible_schedule(inst, graph, weights)
    init_eval = evaluate_schedule(inst, init, weights)

    call_idx = {"n": 0}

    def failing_repair(instance, g, current, destroyed, editable, w, tl, seed):
        call_idx["n"] += 1
        mode = call_idx["n"] % 4
        if mode == 1:
            return RepairResult(SolverStatus.INFEASIBLE, None, {}, 1.0, "simulated infeasible")
        if mode == 2:
            return RepairResult(SolverStatus.UNKNOWN, None, {}, 1.0, "simulated timeout")
        if mode == 3:
            return RepairResult(SolverStatus.ERROR, None, {}, 1.0, "simulated error")
        # Return an invalid candidate with broken unserved list
        corrupt = current.model_copy(deep=True)
        corrupt.unserved_demands = []
        return RepairResult(SolverStatus.FEASIBLE, corrupt, {}, 1.0, "simulated invalid candidate")

    out = run_alns(
        inst, graph, init, weights=weights, iterations=8, seed=42, repair_fn=failing_repair
    )
    assert out.best_validation.valid
    assert out.best_eval.total_cost == init_eval.total_cost
    assert out.infeasible_or_invalid_candidates == 8
    assert out.accepted_candidates == 0


def test_alns_determinism_and_distinct_operators():
    inst = get_instance("demo-small", seed=42)
    graph = TimeExpandedGraph(inst)
    weights = load_objective_weights()
    init = build_initial_feasible_schedule(inst, graph, weights)

    # Confirm the three destroy operators produce distinct selections
    selections = {}
    for op in DESTROY_OPERATORS:
        d_set, r_set = select_neighbourhood(op, inst, init, random.Random(42))
        assert len(d_set) > 0 and len(r_set) > 0
        selections[op] = d_set
    assert len({frozenset(v) for v in selections.values()}) >= 2

    # Determinism across repeated runs with identical seed & budget
    out1 = run_alns(inst, graph, init, weights=weights, iterations=20, time_limit_s=15.0, cpsat_time_limit_s=1.5, seed=42)
    out2 = run_alns(inst, graph, init, weights=weights, iterations=20, time_limit_s=15.0, cpsat_time_limit_s=1.5, seed=42)

    assert out1.best_validation.valid
    assert out2.best_validation.valid
    assert out1.best_eval.total_cost == out2.best_eval.total_cost
    assert out1.best_eval.total_cost <= out1.initial_eval.total_cost
    assert sum(out1.operator_counts.values()) == 20
