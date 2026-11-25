export type OperationKind = 'WAIT' | 'EMPTY_MOVE' | 'LOAD' | 'LOADED_MOVE' | 'UNLOAD';

export interface Operation {
  rake_id: string;
  kind: OperationKind;
  origin: string;
  destination: string;
  start_hour: number;
  end_hour: number;
  demand_id: string | null;
}

export interface RakeSchedule {
  rake_id: string;
  operations: Operation[];
}

export interface FeasibilityReport {
  valid: boolean;
  checked_constraints: string[];
  violations: string[];
}

export interface ObjectiveComponents {
  unserved: number | null;
  lateness: number | null;
  empty: number | null;
  detention: number | null;
}

export interface ScheduleMetrics {
  demands_served: number | null;
  total_demands: number | null;
  empty_movement: number | null;
  total_lateness_hours: number | null;
  total_detention_hours: number | null;
}

export interface UnservedDemandDetail {
  demand_id: string;
  origin: string;
  destination: string;
  quantity: number;
  release_hour: number;
  due_hour: number;
  commodity_class: string;
  reason: string;
}

export interface ForecastSummary {
  scenario: string;
  optimization_label: string;
  p10_total_demands: number;
  p50_total_demands: number;
  p90_total_demands: number;
  units: string;
  heldout_pinball_loss: Record<string, number>;
  heldout_interval_coverage_p10_p90: number;
  train_periods: number;
  val_periods: number;
  synthetic_limitation_note: string;
  scenario_demand_multiplier: number;
  scenario_demands_count: number;
}

export interface StationInfo {
  station_id: string;
  name: string;
  role: string;
  loading_capacity: number;
  x: number;
  y: number;
}

export interface SectionInfo {
  section_id: string;
  from_station: string;
  to_station: string;
  travel_hours: number;
  bidirectional: boolean;
  distance_km: number;
}

export interface DemandInfo {
  demand_id: string;
  origin: string;
  destination: string;
  quantity: number;
  release_hour: number;
  due_hour: number;
  priority: number;
  commodity_class: string;
}

export interface RakeInfo {
  rake_id: string;
  initial_station: string;
  available_from_hour: number;
  commodity_class: string;
  capacity_units: number;
}

export interface InstanceSummary {
  instance_id: string;
  horizon_hours: number;
  time_bucket_hours: number;
  num_stations: number;
  num_sections: number;
  num_rakes: number;
  num_demands: number;
  discretization_note: string;
  assumptions: string[];
  stations: StationInfo[];
  sections: SectionInfo[];
  rakes: RakeInfo[];
  demands: DemandInfo[];
}

export interface ExperimentResult {
  schema_version: string;
  run_id: string;
  timestamp_utc: string;
  instance_id: string;
  seed: number;
  scenario: string;
  method: string;
  status: string;
  failure_reason: string | null;
  solution_claim: string;
  feasibility: FeasibilityReport;
  initial_cost: number | null;
  best_cost: number | null;
  improvement_pct: number | null;
  improvement_note: string | null;
  initial_objective_components: ObjectiveComponents | null;
  objective_components: ObjectiveComponents;
  initial_metrics: ScheduleMetrics | null;
  metrics: ScheduleMetrics;
  schedule: RakeSchedule[];
  unserved_demands: UnservedDemandDetail[];
  forecast_summary: ForecastSummary | null;
  learned_selector_info: Record<string, unknown> | null;
  instance_summary: InstanceSummary | null;
  diagnostics_path: string;
  elapsed_ms: number | null;
}

export interface IterationTrace {
  iteration: number;
  operator: string;
  selector_mode: string;
  destroyed_demands: string[];
  editable_rakes: string[];
  cpsat_status: string;
  cpsat_ms: number;
  candidate_valid: boolean;
  validation_violations: string[];
  candidate_cost: number | null;
  incumbent_cost: number;
  best_cost: number;
  accepted: boolean;
  decision_reason: string;
  improved_best: boolean;
}

export interface DiagnosticsPayload {
  schema_version: string;
  run_id: string;
  instance_id: string;
  seed: number;
  scenario: string;
  method: string;
  objective_weights: {
    disclaimer: string;
    weights: Record<string, { value: number; units: string; rationale: string }>;
  };
  feasibility_report: FeasibilityReport;
  operator_counts: Record<string, number>;
  cpsat_status_counts: Record<string, number>;
  infeasible_or_invalid_candidates: number;
  accepted_candidates: number;
  improvements_count: number;
  total_cpsat_ms: number;
  iterations: IterationTrace[];
  logs: string[];
  learned_selector_info: Record<string, unknown> | null;
}

export interface SavedRunSummary {
  run_id: string;
  timestamp_utc: string;
  instance_id: string;
  seed: number;
  scenario: string;
  method: string;
  status: string;
  valid: boolean;
  initial_cost: number | null;
  best_cost: number | null;
  improvement_pct: number | null;
  demands_served: number | null;
  total_demands: number | null;
  elapsed_ms: number | null;
}

export interface ExperimentRequestPayload {
  instance_id: string;
  seed: number;
  scenario: string;
  mode: string;
  iterations: number;
  time_limit_s: number;
  cpsat_time_limit_s: number;
}

export interface ForecastPreviewResponse {
  summary: ForecastSummary;
  validation_series: Array<{
    period: number;
    actual: number;
    p10: number;
    p50: number;
    p90: number;
  }>;
}

export interface BenchmarkAggregate {
  scenario: string;
  requested_mode: string;
  methods_executed: string[];
  n_seeds: number;
  all_valid: boolean;
  mean_initial_cost: number | null;
  mean_best_cost: number | null;
  min_best_cost: number | null;
  max_best_cost: number | null;
  mean_improvement_pct: number | null;
  mean_demands_served: number | null;
}

export interface BenchmarkResponse {
  available: boolean;
  summary: {
    generated_at_utc: string;
    instance_id: string;
    seeds: number[];
    scenarios: string[];
    iterations: number;
    note: string;
    aggregates: BenchmarkAggregate[];
  } | null;
}

export interface MetaResponse {
  schema_version: string;
  instances: Array<{ instance_id: string; label: string; default: boolean }>;
  scenarios: Array<{ id: string; label: string }>;
  modes: Array<{ id: string; label: string }>;
  objective_weights: {
    disclaimer: string;
    weights: Record<string, { value: number; units: string; rationale: string }>;
  };
  learned_selector: Record<string, unknown>;
  learned_selector_meta: Record<string, unknown> | null;
}
