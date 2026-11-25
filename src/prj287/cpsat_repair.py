"""Bounded Google OR-Tools CP-SAT local neighbourhood repair respecting frozen operations."""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from ortools.sat.python import cp_model

from prj287.config import ObjectiveWeights, load_objective_weights
from prj287.graph import TimeExpandedGraph
from prj287.initial_schedule import expand_demand_service_ops
from prj287.models import (
    Demand,
    Operation,
    OperationKind,
    RailwayInstance,
    RakeSchedule,
    ScheduleSolution,
    SolverStatus,
)

OBJ_SCALE = 100


@dataclass(frozen=True)
class FrozenAnchor:
    demand_id: str
    origin: str
    destination: str
    load_start: int
    unload_end: int
    ops: List[Operation]


@dataclass(frozen=True)
class RepairResult:
    status: SolverStatus
    solution: Optional[ScheduleSolution]
    frozen_operations: Dict[str, List[Operation]]
    cpsat_ms: float
    message: str


def _extract_served_demand_blocks(
    rake_sched: RakeSchedule,
) -> Dict[str, List[Operation]]:
    blocks: Dict[str, List[Operation]] = defaultdict(list)
    for op in rake_sched.operations:
        if op.demand_id is not None:
            blocks[op.demand_id].append(op)
    return blocks


def repair_neighbourhood_cpsat(
    instance: RailwayInstance,
    graph: TimeExpandedGraph,
    current_solution: ScheduleSolution,
    destroyed_demands: Set[str],
    editable_rakes: Set[str],
    weights: Optional[ObjectiveWeights] = None,
    time_limit_s: float = 1.5,
    seed: int = 42,
) -> RepairResult:
    """Solve exact local neighbourhood repair with OR-Tools CP-SAT while freezing unaffected ops."""
    t0 = time.perf_counter()
    w = weights or load_objective_weights()
    dt = instance.time_bucket_hours
    H = instance.horizon_hours

    demand_map: Dict[str, Demand] = {d.demand_id: d for d in instance.demands}
    rake_map = {r.rake_id: r for r in instance.rakes}
    station_cap = {s.station_id: s.loading_capacity for s in instance.stations}
    sched_by_rake: Dict[str, RakeSchedule] = {rs.rake_id: rs for rs in current_solution.rakes}

    # 1. Identify frozen operations, frozen anchors on editable rakes, and fixed terminal usage
    frozen_operations: Dict[str, List[Operation]] = {}
    frozen_anchors_by_rake: Dict[str, List[FrozenAnchor]] = {rid: [] for rid in editable_rakes}
    fixed_terminal_usage: Dict[Tuple[str, int], int] = defaultdict(int)
    locked_served_demands: Set[str] = set()

    for rake in instance.rakes:
        rid = rake.rake_id
        rs = sched_by_rake[rid]
        if rid not in editable_rakes:
            # Entire rake timeline is frozen verbatim
            frozen_operations[rid] = list(rs.operations)
            for op in rs.operations:
                if op.demand_id is not None:
                    locked_served_demands.add(op.demand_id)
                if op.kind in (OperationKind.LOAD, OperationKind.UNLOAD):
                    for t in range(op.start_hour, op.end_hour, dt):
                        fixed_terminal_usage[(op.origin, t)] += 1
        else:
            blocks = _extract_served_demand_blocks(rs)
            anchors: List[FrozenAnchor] = []
            f_ops: List[Operation] = []
            for did, ops in blocks.items():
                if did not in destroyed_demands:
                    locked_served_demands.add(did)
                    load_op = ops[0]
                    unload_op = ops[-1]
                    anchors.append(
                        FrozenAnchor(
                            demand_id=did,
                            origin=load_op.origin,
                            destination=unload_op.destination,
                            load_start=load_op.start_hour,
                            unload_end=unload_op.end_hour,
                            ops=list(ops),
                        )
                    )
                    f_ops.extend(ops)
                    for op in ops:
                        if op.kind in (OperationKind.LOAD, OperationKind.UNLOAD):
                            for t in range(op.start_hour, op.end_hour, dt):
                                fixed_terminal_usage[(op.origin, t)] += 1
            anchors.sort(key=lambda a: a.load_start)
            frozen_anchors_by_rake[rid] = anchors
            frozen_operations[rid] = f_ops

    # Free demands are those in destroyed_demands that are not locked on non-editable rakes
    free_demand_ids = sorted(
        did for did in destroyed_demands if did in demand_map and did not in locked_served_demands
    )
    if not free_demand_ids or not editable_rakes:
        elapsed = (time.perf_counter() - t0) * 1000.0
        return RepairResult(
            status=SolverStatus.OPTIMAL,
            solution=current_solution.model_copy(deep=True),
            frozen_operations=frozen_operations,
            cpsat_ms=round(elapsed, 3),
            message="Empty editable neighbourhood; incumbent preserved.",
        )

    # Precompute service durations and feasible start buckets for free demands
    service_dur: Dict[str, int] = {}
    loaded_travel_map: Dict[str, int] = {}
    feasible_buckets: Dict[str, List[int]] = {}
    for did in free_demand_ids:
        d = demand_map[did]
        lt = graph.shortest_travel_hours(d.origin, d.destination)
        if lt is None:
            feasible_buckets[did] = []
            continue
        sd = instance.load_hours + lt + instance.unload_hours
        service_dur[did] = sd
        loaded_travel_map[did] = lt
        min_start = d.release_hour
        if min_start % dt != 0:
            min_start = ((min_start // dt) + 1) * dt
        max_start = H - sd
        buckets = [t // dt for t in range(min_start, max_start + 1, dt)]
        feasible_buckets[did] = buckets

    try:
        model = cp_model.CpModel()

        # Demand-level variables
        served_on: Dict[Tuple[str, str], cp_model.IntVar] = {}
        is_served: Dict[str, cp_model.IntVar] = {}
        unserved_var: Dict[str, cp_model.IntVar] = {}
        start_hour_var: Dict[str, cp_model.IntVar] = {}
        lateness_var: Dict[str, cp_model.IntVar] = {}
        load_at_bucket: Dict[Tuple[str, int], cp_model.IntVar] = {}

        compat_rakes_for_demand: Dict[str, List[str]] = {did: [] for did in free_demand_ids}
        compat_demands_for_rake: Dict[str, List[str]] = {rid: [] for rid in sorted(editable_rakes)}

        for did in free_demand_ids:
            d = demand_map[did]
            buckets = feasible_buckets[did]
            is_s = model.NewBoolVar(f"is_served_{did}")
            un_s = model.NewBoolVar(f"unserved_{did}")
            model.Add(is_s + un_s == 1)
            is_served[did] = is_s
            unserved_var[did] = un_s

            if not buckets:
                model.Add(is_s == 0)
                start_hour_var[did] = model.NewConstant(d.release_hour)
                lateness_var[did] = model.NewConstant(0)
                continue

            for rid in sorted(editable_rakes):
                rake = rake_map[rid]
                if rake.commodity_class == d.commodity_class and rake.capacity_units >= d.quantity:
                    sv = model.NewBoolVar(f"served_{did}_{rid}")
                    served_on[(did, rid)] = sv
                    compat_rakes_for_demand[did].append(rid)
                    compat_demands_for_rake[rid].append(did)

            if not compat_rakes_for_demand[did]:
                model.Add(is_s == 0)
                start_hour_var[did] = model.NewConstant(buckets[0] * dt)
                lateness_var[did] = model.NewConstant(0)
                continue

            model.Add(sum(served_on[(did, rid)] for rid in compat_rakes_for_demand[did]) == is_s)

            sh = model.NewIntVar(buckets[0] * dt, buckets[-1] * dt, f"start_{did}")
            start_hour_var[did] = sh

            # Channel exact discrete start buckets for terminal capacity and step alignment
            b_vars = []
            for b in buckets:
                bv = model.NewBoolVar(f"load_{did}_b{b}")
                load_at_bucket[(did, b)] = bv
                b_vars.append(bv)
                model.Add(sh == b * dt).OnlyEnforceIf(bv)
            model.Add(sum(b_vars) == is_s)

            # Lateness variable
            max_late = max(0, buckets[-1] * dt + service_dur[did] - d.due_hour)
            lv = model.NewIntVar(0, max_late, f"late_{did}")
            model.Add(lv >= sh + service_dur[did] - d.due_hour).OnlyEnforceIf(is_s)
            model.Add(lv == 0).OnlyEnforceIf(is_s.Not())
            lateness_var[did] = lv

        # Per-rake routing & sequencing flow variables
        arc_vars: Dict[Tuple[str, str, str], cp_model.IntVar] = {}
        end_arc_vars: Dict[Tuple[str, str], cp_model.IntVar] = {}
        wait_vars: Dict[Tuple[str, str, str], cp_model.IntVar] = {}
        empty_cost_terms: List[cp_model.LinearExpr] = []
        wait_cost_terms: List[cp_model.IntVar] = []

        w_u_int = int(round(w.w_u * OBJ_SCALE))
        w_l_int = int(round(w.w_l * OBJ_SCALE))
        w_e_int = int(round(w.w_e * OBJ_SCALE))
        w_d_int = int(round(w.w_d * OBJ_SCALE))

        for rid in sorted(editable_rakes):
            rake = rake_map[rid]
            anchors = frozen_anchors_by_rake[rid]
            anchor_idx = {a.demand_id: idx for idx, a in enumerate(anchors)}
            anchor_map = {a.demand_id: a for a in anchors}
            free_for_r = compat_demands_for_rake[rid]

            start_node = "__START__"
            nodes: List[str] = [start_node] + [a.demand_id for a in anchors] + free_for_r

            def node_end_station(nid: str) -> str:
                if nid == start_node:
                    return rake.initial_station
                if nid in anchor_map:
                    return anchor_map[nid].destination
                return demand_map[nid].destination

            def node_start_station(nid: str) -> str:
                if nid in anchor_map:
                    return anchor_map[nid].origin
                return demand_map[nid].origin

            def node_min_end(nid: str) -> int:
                if nid == start_node:
                    return rake.available_from_hour
                if nid in anchor_map:
                    return anchor_map[nid].unload_end
                return feasible_buckets[nid][0] * dt + service_dur[nid]

            def node_max_start(nid: str) -> int:
                if nid in anchor_map:
                    return anchor_map[nid].load_start
                return feasible_buckets[nid][-1] * dt

            def node_end_expr(nid: str):
                if nid == start_node:
                    return rake.available_from_hour
                if nid in anchor_map:
                    return anchor_map[nid].unload_end
                return start_hour_var[nid] + service_dur[nid]

            def node_start_expr(nid: str):
                if nid in anchor_map:
                    return anchor_map[nid].load_start
                return start_hour_var[nid]

            out_arcs: Dict[str, List[cp_model.IntVar]] = {n: [] for n in nodes}
            in_arcs: Dict[str, List[cp_model.IntVar]] = {n: [] for n in nodes}

            for u in nodes:
                for v in nodes:
                    if v == start_node or u == v:
                        continue
                    # Preserve chronological order across frozen anchors (cannot skip an anchor)
                    if u == start_node and v in anchor_idx and anchor_idx[v] != 0:
                        continue
                    if u in anchor_idx and v in anchor_idx and anchor_idx[v] != anchor_idx[u] + 1:
                        continue

                    et = graph.shortest_travel_hours(node_end_station(u), node_start_station(v))
                    if et is None:
                        continue
                    if node_min_end(u) + et > node_max_start(v):
                        continue

                    av = model.NewBoolVar(f"arc_{rid}_{u}_{v}")
                    arc_vars[(rid, u, v)] = av
                    out_arcs[u].append(av)
                    in_arcs[v].append(av)

                    # Time continuity & exact waiting time
                    end_u = node_end_expr(u)
                    start_v = node_start_expr(v)
                    model.Add(end_u + et <= start_v).OnlyEnforceIf(av)

                    max_wait = max(0, node_max_start(v) - node_min_end(u) - et)
                    wv = model.NewIntVar(0, max_wait, f"wait_{rid}_{u}_{v}")
                    model.Add(wv == start_v - end_u - et).OnlyEnforceIf(av)
                    model.Add(wv == 0).OnlyEnforceIf(av.Not())
                    wait_vars[(rid, u, v)] = wv

                    if et > 0:
                        empty_cost_terms.append(et * av)
                    wait_cost_terms.append(wv)

                # Sink (end of rake schedule) arcs
                can_end = False
                if u == start_node and len(anchors) == 0:
                    can_end = True
                elif u in anchor_idx and anchor_idx[u] == len(anchors) - 1:
                    can_end = True
                elif u not in anchor_idx and u != start_node:
                    if not anchors or node_max_start(u) >= anchors[-1].unload_end:
                        can_end = True

                if can_end:
                    ev = model.NewBoolVar(f"end_{rid}_{u}")
                    end_arc_vars[(rid, u)] = ev
                    out_arcs[u].append(ev)

            # Flow conservation constraints
            model.Add(sum(out_arcs[start_node]) == 1)
            for a in anchors:
                model.Add(sum(in_arcs[a.demand_id]) == 1)
                model.Add(sum(out_arcs[a.demand_id]) == 1)
            for did in free_for_r:
                sv = served_on[(did, rid)]
                model.Add(sum(in_arcs[did]) == sv)
                model.Add(sum(out_arcs[did]) == sv)
            model.Add(
                sum(end_arc_vars[(rid, u)] for u in nodes if (rid, u) in end_arc_vars) == 1
            )

        # Terminal loading/unloading bay capacity constraints (hard)
        if instance.enforce_terminal_capacity:
            dyn_terminal_terms: Dict[Tuple[str, int], List[cp_model.IntVar]] = defaultdict(list)
            for did in free_demand_ids:
                d = demand_map[did]
                buckets = feasible_buckets[did]
                if not buckets or not compat_rakes_for_demand[did]:
                    continue
                lt = loaded_travel_map[did]
                for b in buckets:
                    bv = load_at_bucket[(did, b)]
                    load_start = b * dt
                    unload_start = load_start + instance.load_hours + lt
                    for t in range(load_start, load_start + instance.load_hours, dt):
                        dyn_terminal_terms[(d.origin, t)].append(bv)
                    for t in range(unload_start, unload_start + instance.unload_hours, dt):
                        dyn_terminal_terms[(d.destination, t)].append(bv)

            for (sid, bucket_t), terms in dyn_terminal_terms.items():
                fixed_cnt = fixed_terminal_usage.get((sid, bucket_t), 0)
                cap = station_cap[sid]
                if fixed_cnt > cap:
                    # Pre-existing fixed violation; infeasible subproblem
                    elapsed = (time.perf_counter() - t0) * 1000.0
                    return RepairResult(
                        status=SolverStatus.INFEASIBLE,
                        solution=None,
                        frozen_operations=frozen_operations,
                        cpsat_ms=round(elapsed, 3),
                        message=f"Fixed terminal usage at ({sid}, {bucket_t}h) exceeds capacity.",
                    )
                model.Add(sum(terms) <= cap - fixed_cnt)

        # Exact shared objective over editable neighbourhood
        obj_terms = []
        for did in free_demand_ids:
            d = demand_map[did]
            obj_terms.append(w_u_int * d.quantity * unserved_var[did])
            obj_terms.append(w_l_int * lateness_var[did])
        if empty_cost_terms:
            obj_terms.append(w_e_int * sum(empty_cost_terms))
        if wait_cost_terms:
            obj_terms.append(w_d_int * sum(wait_cost_terms))
        model.Minimize(sum(obj_terms))

        # Solve bounded CP-SAT subproblem deterministically
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = float(time_limit_s)
        solver.parameters.num_search_workers = 1
        solver.parameters.random_seed = int(seed)

        raw_status = solver.Solve(model)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        status_map = {
            cp_model.OPTIMAL: SolverStatus.OPTIMAL,
            cp_model.FEASIBLE: SolverStatus.FEASIBLE,
            cp_model.INFEASIBLE: SolverStatus.INFEASIBLE,
            cp_model.MODEL_INVALID: SolverStatus.ERROR,
            cp_model.UNKNOWN: SolverStatus.UNKNOWN,
        }
        mapped_status = status_map.get(raw_status, SolverStatus.UNKNOWN)

        if mapped_status not in (SolverStatus.OPTIMAL, SolverStatus.FEASIBLE):
            return RepairResult(
                status=mapped_status,
                solution=None,
                frozen_operations=frozen_operations,
                cpsat_ms=elapsed_ms,
                message=f"CP-SAT local repair returned {mapped_status.value}.",
            )

        # Reassemble complete schedule from CP-SAT solution
        new_rake_schedules: List[RakeSchedule] = []
        served_all: Set[str] = set()

        for rake in instance.rakes:
            rid = rake.rake_id
            if rid not in editable_rakes:
                rs_copy = sched_by_rake[rid].model_copy(deep=True)
                new_rake_schedules.append(rs_copy)
                for op in rs_copy.operations:
                    if op.demand_id is not None:
                        served_all.add(op.demand_id)
                continue

            anchors = frozen_anchors_by_rake[rid]
            anchor_map = {a.demand_id: a for a in anchors}
            free_for_r = compat_demands_for_rake[rid]
            nodes = ["__START__"] + [a.demand_id for a in anchors] + free_for_r

            # Follow active successor arcs from __START__
            ordered_tasks: List[str] = []
            cur = "__START__"
            visited = {cur}
            while True:
                if (rid, cur) in end_arc_vars and solver.Value(end_arc_vars[(rid, cur)]) == 1:
                    break
                nxt_found: Optional[str] = None
                for v in nodes:
                    if (rid, cur, v) in arc_vars and solver.Value(arc_vars[(rid, cur, v)]) == 1:
                        nxt_found = v
                        break
                if nxt_found is None or nxt_found in visited:
                    return RepairResult(
                        status=SolverStatus.ERROR,
                        solution=None,
                        frozen_operations=frozen_operations,
                        cpsat_ms=elapsed_ms,
                        message=f"Broken successor chain reconstructed for rake {rid}.",
                    )
                ordered_tasks.append(nxt_found)
                visited.add(nxt_found)
                cur = nxt_found

            # Expand continuous operation chain
            ops_chain: List[Operation] = []
            curr_stn = rake.initial_station
            curr_h = rake.available_from_hour
            for tid in ordered_tasks:
                if tid in anchor_map:
                    anc = anchor_map[tid]
                    # Build empty moves & wait leading into frozen anchor, then append exact frozen ops
                    if curr_stn != anc.origin:
                        empty_edges = graph.shortest_path_edges(curr_stn, anc.origin)
                        if empty_edges is None:
                            return RepairResult(
                                status=SolverStatus.ERROR,
                                solution=None,
                                frozen_operations=frozen_operations,
                                cpsat_ms=elapsed_ms,
                                message=f"No empty path to frozen anchor {tid}.",
                            )
                        for edge in empty_edges:
                            ops_chain.append(
                                Operation(
                                    rake_id=rid,
                                    kind=OperationKind.EMPTY_MOVE,
                                    origin=edge.from_station,
                                    destination=edge.to_station,
                                    start_hour=curr_h,
                                    end_hour=curr_h + edge.travel_hours,
                                    demand_id=None,
                                )
                            )
                            curr_h += edge.travel_hours
                            curr_stn = edge.to_station
                    if curr_h < anc.load_start:
                        ops_chain.append(
                            Operation(
                                rake_id=rid,
                                kind=OperationKind.WAIT,
                                origin=curr_stn,
                                destination=curr_stn,
                                start_hour=curr_h,
                                end_hour=anc.load_start,
                                demand_id=None,
                            )
                        )
                        curr_h = anc.load_start
                    ops_chain.extend(op.model_copy(deep=True) for op in anc.ops)
                    curr_stn = anc.destination
                    curr_h = anc.unload_end
                    served_all.add(tid)
                else:
                    d = demand_map[tid]
                    l_start = int(solver.Value(start_hour_var[tid]))
                    expanded = expand_demand_service_ops(
                        instance=instance,
                        graph=graph,
                        rake=rake,
                        curr_station=curr_stn,
                        curr_hour=curr_h,
                        demand=d,
                        load_start_hour=l_start,
                    )
                    if expanded is None:
                        return RepairResult(
                            status=SolverStatus.ERROR,
                            solution=None,
                            frozen_operations=frozen_operations,
                            cpsat_ms=elapsed_ms,
                            message=f"Failed to expand demand {tid} on rake {rid} at {l_start}h.",
                        )
                    new_ops, end_stn, end_h = expanded
                    ops_chain.extend(new_ops)
                    curr_stn = end_stn
                    curr_h = end_h
                    served_all.add(tid)

            new_rake_schedules.append(RakeSchedule(rake_id=rid, operations=ops_chain))

        unserved_all = sorted(d.demand_id for d in instance.demands if d.demand_id not in served_all)
        candidate = ScheduleSolution(rakes=new_rake_schedules, unserved_demands=unserved_all)
        return RepairResult(
            status=mapped_status,
            solution=candidate,
            frozen_operations=frozen_operations,
            cpsat_ms=elapsed_ms,
            message=f"Local repair subproblem solved with status {mapped_status.value}.",
        )

    except Exception as exc:
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return RepairResult(
            status=SolverStatus.ERROR,
            solution=None,
            frozen_operations=frozen_operations,
            cpsat_ms=elapsed_ms,
            message=f"CP-SAT repair exception: {exc}",
        )
