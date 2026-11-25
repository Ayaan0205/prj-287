"""Domain models, versioned result contract (schema v1.0), and diagnostics schemas."""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class OperationKind(str, Enum):
    WAIT = "WAIT"
    EMPTY_MOVE = "EMPTY_MOVE"
    LOAD = "LOAD"
    LOADED_MOVE = "LOADED_MOVE"
    UNLOAD = "UNLOAD"


class SolverStatus(str, Enum):
    OPTIMAL = "OPTIMAL"
    FEASIBLE = "FEASIBLE"
    INFEASIBLE = "INFEASIBLE"
    UNKNOWN = "UNKNOWN"
    ERROR = "ERROR"


class Station(BaseModel):
    station_id: str
    name: str
    role: str = "hub"  # origin_terminal | hub | destination_terminal
    loading_capacity: int = 2
    x: float = 0.0  # Synthetic schematic layout coordinate (NOT GIS)
    y: float = 0.0  # Synthetic schematic layout coordinate (NOT GIS)


class Section(BaseModel):
    section_id: str
    from_station: str
    to_station: str
    travel_hours: int
    bidirectional: bool = True
    distance_km: float = 100.0  # Synthetic distance for reporting only


class Rake(BaseModel):
    rake_id: str
    initial_station: str
    available_from_hour: int = 0
    commodity_class: str = "BULK"
    capacity_units: int = 1


class Demand(BaseModel):
    demand_id: str
    origin: str
    destination: str
    quantity: int = 1  # Explicit rake-equivalents
    release_hour: int
    due_hour: int
    priority: int = 1
    commodity_class: str = "BULK"


class RailwayInstance(BaseModel):
    instance_id: str
    seed: int
    horizon_hours: int = 36
    time_bucket_hours: int = 3
    load_hours: int = 3
    unload_hours: int = 3
    enforce_terminal_capacity: bool = True
    discretization_note: str = (
        "All travel, loading, unloading, release, and due times are discretized to multiples of "
        "time_bucket_hours (3h default) to preserve exact arc consistency."
    )
    assumptions: List[str] = Field(default_factory=lambda: [
        "Synthetic railway network, demands, and experimental penalty weights (not Indian Railways operational data).",
        "Hard constraints modelled and independently verified: asset continuity, time feasibility, demand allocation & commodity compatibility, directed physical routing, rake exclusivity, terminal loading/unloading capacity, and frozen-operation preservation during local repair.",
        "Out of scope for MVP: crew rostering, locomotive assignment, signalling headways, rake maintenance windows, and rake formation splitting.",
    ])
    stations: List[Station]
    sections: List[Section]
    rakes: List[Rake]
    demands: List[Demand]


class Operation(BaseModel):
    rake_id: str
    kind: OperationKind
    origin: str
    destination: str
    start_hour: int
    end_hour: int
    demand_id: Optional[str] = None


class RakeSchedule(BaseModel):
    rake_id: str
    operations: List[Operation] = Field(default_factory=list)


class ScheduleSolution(BaseModel):
    rakes: List[RakeSchedule]
    unserved_demands: List[str] = Field(default_factory=list)


class FeasibilityReport(BaseModel):
    valid: bool
    checked_constraints: List[str] = Field(default_factory=list)
    violations: List[str] = Field(default_factory=list)


class ObjectiveComponents(BaseModel):
    unserved: Optional[float] = None
    lateness: Optional[float] = None
    empty: Optional[float] = None
    detention: Optional[float] = None


class ScheduleMetrics(BaseModel):
    demands_served: Optional[int] = None
    total_demands: Optional[int] = None
    empty_movement: Optional[float] = None  # empty rake-hours
    total_lateness_hours: Optional[float] = None
    total_detention_hours: Optional[float] = None


class UnservedDemandDetail(BaseModel):
    demand_id: str
    origin: str
    destination: str
    quantity: int
    release_hour: int
    due_hour: int
    commodity_class: str
    reason: str = "unallocated_within_constraints_or_budget"


class IterationTrace(BaseModel):
    iteration: int
    operator: str
    selector_mode: str
    destroyed_demands: List[str]
    editable_rakes: List[str]
    cpsat_status: SolverStatus
    cpsat_ms: float
    candidate_valid: bool
    validation_violations: List[str] = Field(default_factory=list)
    candidate_cost: Optional[float] = None
    incumbent_cost: float
    best_cost: float
    accepted: bool
    decision_reason: str
    improved_best: bool = False


class ForecastSummary(BaseModel):
    scenario: str
    optimization_label: str  # e.g. "scenario_conditioned_single_run" or "point_forecast_based"
    p10_total_demands: float
    p50_total_demands: float
    p90_total_demands: float
    units: str = "rake-equivalent freight requests over 36h horizon"
    heldout_pinball_loss: Dict[str, float] = Field(default_factory=dict)
    heldout_interval_coverage_p10_p90: float = 0.0
    train_periods: int = 0
    val_periods: int = 0
    synthetic_limitation_note: str = (
        "Forecast quantiles are fitted on synthetic historical demand with declared seasonal/trend "
        "patterns and stochastic noise using a strict chronological train/validation split."
    )
    scenario_demand_multiplier: float = 1.0
    scenario_demands_count: int = 0


class ExperimentRequest(BaseModel):
    instance_id: str = "demo-small"
    seed: int = 42
    scenario: str = "base"  # low | base | high | disrupted
    mode: str = "classical"  # classical | learned
    iterations: int = Field(default=60, ge=0, le=200)
    time_limit_s: float = Field(default=15.0, ge=0.5, le=120.0)
    cpsat_time_limit_s: float = Field(default=1.5, ge=0.1, le=10.0)


class ExperimentResult(BaseModel):
    schema_version: str = "1.0"
    run_id: str
    timestamp_utc: str
    instance_id: str
    seed: int
    scenario: str
    method: str
    status: str  # COMPLETED | FAILED | INFEASIBLE_INITIAL
    failure_reason: Optional[str] = None
    solution_claim: str = "best_feasible_found"
    feasibility: FeasibilityReport
    initial_cost: Optional[float] = None
    best_cost: Optional[float] = None
    improvement_pct: Optional[float] = None
    improvement_note: Optional[str] = None
    initial_objective_components: Optional[ObjectiveComponents] = None
    objective_components: ObjectiveComponents
    initial_metrics: Optional[ScheduleMetrics] = None
    metrics: ScheduleMetrics
    schedule: List[RakeSchedule]
    unserved_demands: List[UnservedDemandDetail]
    forecast_summary: Optional[ForecastSummary] = None
    learned_selector_info: Optional[Dict[str, Any]] = None
    instance_summary: Optional[Dict[str, Any]] = None
    diagnostics_path: str
    elapsed_ms: Optional[float] = None


class DiagnosticsPayload(BaseModel):
    schema_version: str = "1.0"
    run_id: str
    instance_id: str
    seed: int
    scenario: str
    method: str
    objective_weights: Dict[str, Any]
    feasibility_report: FeasibilityReport
    operator_counts: Dict[str, int]
    cpsat_status_counts: Dict[str, int]
    infeasible_or_invalid_candidates: int
    accepted_candidates: int
    improvements_count: int
    total_cpsat_ms: float
    iterations: List[IterationTrace]
    logs: List[str] = Field(default_factory=list)
    learned_selector_info: Optional[Dict[str, Any]] = None
