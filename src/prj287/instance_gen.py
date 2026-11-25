"""Deterministic seeded railway instance generator and fixed benchmark fixtures."""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Dict, List, Optional

from prj287.config import FIXTURES_DIR
from prj287.graph import TimeExpandedGraph
from prj287.models import Demand, RailwayInstance, Rake, Section, Station


def build_tiny_exact_fixture() -> RailwayInstance:
    """Hand-checkable 4-station, 2-rake, 3-demand fixture with clear optimal structure.

    Optimal solution (hand-verifiable):
    - R1 (at S1, t=0, BULK): serves D1 (S1->S2, rel=0, due=12: LOAD 0-3, MOVE 3-6, UNLOAD 6-9, late=0)
      then empty S2->S3 (9-12) or directly serves D3 (S2->S4, rel=9, due=24: LOAD 9-12, MOVE 12-15, UNLOAD 15-18, late=0).
    - R2 (at S3, t=0, BULK): serves D2 (S3->S4, rel=0, due=12: LOAD 0-3, MOVE 3-6, UNLOAD 6-9, late=0).
    Total unserved=0, lateness=0, empty=0, detention=0 -> Exact optimal cost C* = 0.0!
    """
    stations = [
        Station(station_id="S1", name="North Mine", role="origin_terminal", loading_capacity=2, x=15, y=25),
        Station(station_id="S2", name="Central Yard", role="hub", loading_capacity=2, x=50, y=35),
        Station(station_id="S3", name="West Depot", role="origin_terminal", loading_capacity=2, x=20, y=75),
        Station(station_id="S4", name="East Port", role="destination_terminal", loading_capacity=2, x=85, y=55),
    ]
    sections = [
        Section(section_id="E1", from_station="S1", to_station="S2", travel_hours=3, bidirectional=True, distance_km=120),
        Section(section_id="E2", from_station="S2", to_station="S4", travel_hours=3, bidirectional=True, distance_km=140),
        Section(section_id="E3", from_station="S3", to_station="S4", travel_hours=3, bidirectional=True, distance_km=130),
        Section(section_id="E4", from_station="S2", to_station="S3", travel_hours=3, bidirectional=True, distance_km=110),
        Section(section_id="E5", from_station="S1", to_station="S3", travel_hours=6, bidirectional=True, distance_km=220),
    ]
    rakes = [
        Rake(rake_id="R1", initial_station="S1", available_from_hour=0, commodity_class="BULK", capacity_units=1),
        Rake(rake_id="R2", initial_station="S3", available_from_hour=0, commodity_class="BULK", capacity_units=1),
    ]
    demands = [
        Demand(demand_id="D1", origin="S1", destination="S2", quantity=1, release_hour=0, due_hour=12, priority=2, commodity_class="BULK"),
        Demand(demand_id="D2", origin="S3", destination="S4", quantity=1, release_hour=0, due_hour=12, priority=2, commodity_class="BULK"),
        Demand(demand_id="D3", origin="S2", destination="S4", quantity=1, release_hour=9, due_hour=24, priority=1, commodity_class="BULK"),
    ]
    inst = RailwayInstance(
        instance_id="tiny-exact",
        seed=1,
        horizon_hours=24,
        time_bucket_hours=3,
        load_hours=3,
        unload_hours=3,
        enforce_terminal_capacity=True,
        stations=stations,
        sections=sections,
        rakes=rakes,
        demands=demands,
    )
    g = TimeExpandedGraph(inst)
    assert g.is_strongly_connected()
    return inst


def generate_seeded_instance(
    instance_id: str = "demo-small",
    seed: int = 42,
    num_stations: int = 9,
    num_rakes: int = 7,
    num_demands: int = 18,
    horizon_hours: int = 36,
    time_bucket_hours: int = 3,
) -> RailwayInstance:
    """Generate a deterministic, connected synthetic freight network with non-zero demands."""
    if num_stations < 4 or num_stations > 12:
        raise ValueError("num_stations must be between 4 and 12 for MVP scale.")
    if num_demands <= 0:
        raise ValueError("num_demands must be strictly positive (non-zero benchmark rule).")

    rng = random.Random(seed)

    # Fixed schematic topology for clean 9-station synthetic freight corridor network
    base_station_specs = [
        ("STN-A", "Coal Basin Terminal", "origin_terminal", 2, 10.0, 22.0),
        ("STN-B", "Iron Ore Siding", "origin_terminal", 2, 12.0, 74.0),
        ("STN-C", "West Junction", "hub", 2, 32.0, 46.0),
        ("STN-D", "North Steel Hub", "hub", 2, 48.0, 18.0),
        ("STN-E", "Central Freight Yard", "hub", 2, 54.0, 52.0),
        ("STN-F", "South Logistics Park", "hub", 2, 46.0, 82.0),
        ("STN-G", "East Industrial Hub", "hub", 2, 74.0, 36.0),
        ("STN-H", "Coastal Port North", "destination_terminal", 2, 90.0, 22.0),
        ("STN-I", "Coastal Port South", "destination_terminal", 2, 88.0, 74.0),
        ("STN-J", "Inland Grain Depot", "origin_terminal", 2, 24.0, 14.0),
        ("STN-K", "River Crossing Hub", "hub", 2, 66.0, 68.0),
        ("STN-L", "Dry Port Terminal", "destination_terminal", 2, 92.0, 48.0),
    ]
    stations = [
        Station(station_id=sid, name=name, role=role, loading_capacity=cap, x=x, y=y)
        for sid, name, role, cap, x, y in base_station_specs[:num_stations]
    ]
    station_ids = [s.station_id for s in stations]

    # Connected backbone + cross-corridor edges (all travel_hours are multiples of 3h)
    base_edges = [
        ("STN-A", "STN-C", 3, 130.0),
        ("STN-B", "STN-C", 3, 140.0),
        ("STN-A", "STN-D", 6, 260.0),
        ("STN-C", "STN-D", 3, 125.0),
        ("STN-C", "STN-E", 3, 135.0),
        ("STN-C", "STN-F", 3, 145.0),
        ("STN-B", "STN-F", 6, 250.0),
        ("STN-D", "STN-E", 3, 120.0),
        ("STN-E", "STN-F", 3, 115.0),
        ("STN-D", "STN-G", 3, 150.0),
        ("STN-E", "STN-G", 3, 130.0),
        ("STN-E", "STN-I", 6, 270.0),
        ("STN-F", "STN-I", 6, 265.0),
        ("STN-G", "STN-H", 3, 110.0),
        ("STN-G", "STN-I", 3, 140.0),
        ("STN-H", "STN-I", 6, 240.0),
        ("STN-J", "STN-A", 3, 105.0),
        ("STN-J", "STN-D", 3, 135.0),
        ("STN-K", "STN-E", 3, 115.0),
        ("STN-K", "STN-I", 3, 120.0),
        ("STN-L", "STN-G", 3, 110.0),
        ("STN-L", "STN-H", 3, 100.0),
    ]
    sections: List[Section] = []
    sec_idx = 1
    sid_set = set(station_ids)
    for u, v, th, dist in base_edges:
        if u in sid_set and v in sid_set:
            sections.append(
                Section(
                    section_id=f"SEC-{sec_idx:02d}",
                    from_station=u,
                    to_station=v,
                    travel_hours=th,
                    bidirectional=True,
                    distance_km=dist,
                )
            )
            sec_idx += 1

    # Commodity classes: ~65% BULK, ~35% CONTAINER
    num_bulk_rakes = max(1, round(num_rakes * 0.65))
    rakes: List[Rake] = []
    for i in range(num_rakes):
        cclass = "BULK" if i < num_bulk_rakes else "CONTAINER"
        init_stn = station_ids[(i * 2 + rng.randint(0, 1)) % len(station_ids)]
        avail_hour = rng.choice([0, 0, 0, time_bucket_hours])
        rakes.append(
            Rake(
                rake_id=f"R{i + 1:02d}",
                initial_station=init_stn,
                available_from_hour=avail_hour,
                commodity_class=cclass,
                capacity_units=1,
            )
        )

    # Build temporary graph to ensure generated demands have valid routes and realistic due windows
    temp_inst = RailwayInstance(
        instance_id=instance_id,
        seed=seed,
        horizon_hours=horizon_hours,
        time_bucket_hours=time_bucket_hours,
        load_hours=time_bucket_hours,
        unload_hours=time_bucket_hours,
        enforce_terminal_capacity=True,
        stations=stations,
        sections=sections,
        rakes=rakes,
        demands=[],
    )
    graph = TimeExpandedGraph(temp_inst)
    if not graph.is_strongly_connected():
        raise RuntimeError(f"Generated railway graph for {instance_id} is not strongly connected.")

    origin_pool = [s.station_id for s in stations if s.role in ("origin_terminal", "hub")]
    dest_pool = [s.station_id for s in stations if s.role in ("destination_terminal", "hub")]
    rake_classes = [r.commodity_class for r in rakes]

    demands: List[Demand] = []
    for j in range(num_demands):
        cclass = rake_classes[j % len(rake_classes)]
        # Pick distinct origin and destination with reasonable travel time (<= 9h)
        for _ in range(30):
            orig = rng.choice(origin_pool)
            dst = rng.choice(dest_pool)
            if orig == dst:
                continue
            th = graph.shortest_travel_hours(orig, dst)
            if th is not None and th <= 9:
                break
        else:
            orig, dst = station_ids[0], station_ids[-1]
            th = graph.shortest_travel_hours(orig, dst) or 6

        service_dur = time_bucket_hours + th + time_bucket_hours
        max_release = max(0, horizon_hours - service_dur - time_bucket_hours)
        possible_releases = list(range(0, max_release + 1, time_bucket_hours))
        release_h = rng.choice(possible_releases) if possible_releases else 0

        # Tight-to-moderate due windows so optimization genuinely improves lateness & service
        slack_buckets = rng.choice([0, 1, 1, 2])
        due_h = min(horizon_hours, release_h + service_dur + slack_buckets * time_bucket_hours)
        priority = 2 if rng.random() < 0.35 else 1
        demands.append(
            Demand(
                demand_id=f"D{j + 1:02d}",
                origin=orig,
                destination=dst,
                quantity=1,
                release_hour=release_h,
                due_hour=due_h,
                priority=priority,
                commodity_class=cclass,
            )
        )

    temp_inst.demands = demands
    return temp_inst


def apply_disruption_to_instance(instance: RailwayInstance) -> RailwayInstance:
    """Create an optional disrupted stress-test copy (slower central corridor + reduced hub bays)."""
    disrupted = instance.model_copy(deep=True)
    disrupted.instance_id = f"{instance.instance_id}-disrupted"
    # Slow down central corridor sections by +1 time bucket (3h)
    for sec in disrupted.sections:
        if "STN-E" in (sec.from_station, sec.to_station) or "S2" in (sec.from_station, sec.to_station):
            sec.travel_hours += disrupted.time_bucket_hours
    # Reduce hub terminal loading capacity by 1 (minimum 1)
    for stn in disrupted.stations:
        if stn.station_id in ("STN-E", "STN-C", "S2") and stn.loading_capacity > 1:
            stn.loading_capacity -= 1
    disrupted.assumptions = list(disrupted.assumptions) + [
        "Disruption stress scenario applied: +3h travel delay on central hub corridors and reduced hub loading bay capacity."
    ]
    return disrupted


def save_fixture(instance: RailwayInstance, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(instance.model_dump(), fh, indent=2)


def load_fixture(path: Path) -> RailwayInstance:
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    return RailwayInstance.model_validate(data)


def ensure_default_fixtures() -> Dict[str, Path]:
    """Generate and persist the fixed benchmark fixtures if missing."""
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    paths = {
        "tiny-exact": FIXTURES_DIR / "tiny_exact.json",
        "demo-small": FIXTURES_DIR / "demo_small.json",
    }
    if not paths["tiny-exact"].exists():
        save_fixture(build_tiny_exact_fixture(), paths["tiny-exact"])
    if not paths["demo-small"].exists():
        save_fixture(
            generate_seeded_instance(
                instance_id="demo-small",
                seed=42,
                num_stations=9,
                num_rakes=7,
                num_demands=18,
                horizon_hours=36,
                time_bucket_hours=3,
            ),
            paths["demo-small"],
        )
    return paths


def get_instance(instance_id: str, seed: Optional[int] = None) -> RailwayInstance:
    """Load a named fixture or generate a seeded demo variant deterministically."""
    fixtures = ensure_default_fixtures()
    if instance_id == "tiny-exact":
        return load_fixture(fixtures["tiny-exact"])
    if instance_id == "demo-small":
        if seed is None or seed == 42:
            return load_fixture(fixtures["demo-small"])
        return generate_seeded_instance(
            instance_id="demo-small",
            seed=seed,
            num_stations=9,
            num_rakes=7,
            num_demands=18,
            horizon_hours=36,
            time_bucket_hours=3,
        )
    if instance_id == "demo-medium":
        return generate_seeded_instance(
            instance_id="demo-medium",
            seed=42 if seed is None else seed,
            num_stations=10,
            num_rakes=8,
            num_demands=22,
            horizon_hours=36,
            time_bucket_hours=3,
        )
    raise ValueError(
        f"Unknown instance_id '{instance_id}'. Available: ['demo-small', 'demo-medium', 'tiny-exact']."
    )
