# PRJ-287 — Learning-Augmented Railway Freight Rake Scheduling MVP

A reproducible, synthetic-data research demonstrator for freight rake scheduling under demand uncertainty. The system executes a real end-to-end pipeline:

`Seeded Railway Instance → P10/P50/P90 Quantile Forecast & Scenarios → Time-Expanded Graph → Feasible Initial Schedule → ALNS Destroy (Random / Time-Window / Bottleneck-Geographic) → Bounded OR-Tools CP-SAT Local Repair → Independent Whole-Schedule Validation → Persisted Schema v1.0 Artifacts → Three-View React UI`

> **Research Demonstrator Disclaimer:** This project uses **synthetic railway topologies, synthetic freight demand histories, and experimental penalty weights**. It is **not** dispatch-ready for Indian Railways or any production rail control system. “Feasible” strictly means satisfying all hard constraints encoded and independently verified in this MVP.

---

## Quick Start (Verified Commands)

### 1. Setup (First Time)
```bash
# Python environment
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Frontend dependencies & production bundle
npm --prefix frontend install
npm --prefix frontend run build
```

### 2. Run the Full Demo (Backend API + Built Frontend)
```bash
./scripts/run_demo.sh
```
Open `http://127.0.0.1:8000` in a browser.
- **Plan / Results** (default landing view): displays only the independently validated best feasible schedule, 4 salient summary metrics with units, expandable rake operation chains, explicit unserved demands, before/after objective breakdown, and a synthetic non-GIS corridor schematic.
- **Experiment Setup / Forecast**: configures instance, seed, demand scenario (`low` / `base` / `high` / `disrupted`), policy (`classical` / `learned`), bounded budgets, and displays live P10/P50/P90 forecasts with held-out pinball loss and interval coverage.
- **Diagnostics / Research**: isolates ALNS convergence plots, destroy operator frequencies, CP-SAT subproblem statuses and timings, validation reports, multi-seed method comparisons, raw event logs, and JSON/CSV downloads.

### 3. Run Standalone CLI (Works Without Frontend)
```bash
PYTHONPATH=src .venv/bin/python -m prj287.cli run \
  --instance demo-small --seed 42 --scenario base --mode classical --iterations 60
```

### 4. Run End-to-End Multi-Seed Benchmark (JSON + CSV)
```bash
./scripts/run_benchmark.sh
```
Outputs are saved to `artifacts/benchmark_summary.json`, `artifacts/benchmark_summary.csv`, and individual run folders under `artifacts/runs/`.

### 5. Run Verification Suite & Frontend Build
```bash
.venv/bin/python -m pytest -v
npm --prefix frontend run build
```

---

## Modelling Boundary & Objective Function

### Hard Constraints Independently Validated (`src/prj287/validator.py`)
1. **Asset continuity:** Consecutive operations for each rake match end/start locations and times with zero teleportation or unaccounted gaps.
2. **Time feasibility:** Valid start/end bounds within horizon, exact section travel durations, exact loading/unloading durations, release-time compliance, and contiguous `LOAD → LOADED_MOVE* → UNLOAD` sequences.
3. **Demand allocation:** Zero duplicate service, compatible rake commodity class & capacity, and exact reconciliation of `served + unserved == total_demands`.
4. **Physical routing:** Every `EMPTY_MOVE` and `LOADED_MOVE` uses a valid directed section in the `TimeExpandedGraph`.
5. **Resource exclusivity & terminal capacity:** No overlapping rake operations and terminal loading/unloading bay capacity enforced per `(station, time_bucket)`.
6. **Frozen operations:** Local CP-SAT repair leaves all operations outside the editable neighbourhood unaltered.

### Explicitly Out of Scope (Not Modelled)
- Crew rostering, locomotive assignment, signalling/headway interlocks, rake maintenance windows, rake formation splitting/merging, live FOIS integration, GIS mapping, GNNs, Reinforcement Learning, TFT/DeepAR, Kafka/Kubernetes/PostgreSQL.

### Shared Objective (`config/objective_weights.json`)
$$C = w_u U + w_l L + w_e E + w_d D$$
- `w_u = 1000.0` per unserved rake-equivalent demand unit (`U`)
- `w_l = 40.0` per rake-hour of lateness past due time (`L`)
- `w_e = 18.0` per empty repositioning rake-hour (`E`)
- `w_d = 5.0` per waiting/detention rake-hour (`D`)
- Improvement percentage: `100 * (C_initial - C_best) / C_initial` when `C_initial > 0`, otherwise `N/A`.

---

## Observed Multi-Seed Benchmark Results (`demo-small`, 5 Seeds: 42, 7, 19, 31, 55; 50 Iterations)

All 30 runs were independently validated (`all_valid = true`). The learned selector is an ordinary `scikit-learn` `StandardScaler + LogisticRegression` contextual classifier trained on 8 separate training seeds (`101–108`, 280 rows) and evaluated on 3 held-out seeds (`201–203`, 105 rows, held-out ROC-AUC `0.8378`). It is **not** a GNN or RL policy.

| Scenario | Method | Seeds | Mean Initial Cost | Mean Best Cost | Best Cost Range | Mean Improvement | Mean Served |
|---|---|---:|---:|---:|---|---:|---:|
| Base (P50) | `classical_alns_cp_sat` | 5 | 6087.0 | 4938.4 | [4497, 5740] | 18.77% | 14.6 / 18 |
| Base (P50) | `learned_alns_cp_sat` | 5 | 6087.0 | 4815.4 | [4227, 5602] | 20.94% | 14.6 / 18 |
| Low (P10) | `classical_alns_cp_sat` | 5 | 4235.4 | 3270.4 | [2989, 3791] | 21.75% | 14.0 / 15 |
| Low (P10) | `learned_alns_cp_sat` | 5 | 4235.4 | 3277.0 | [2989, 3839] | 21.62% | 14.0 / 15 |
| High (P90) | `classical_alns_cp_sat` | 5 | 8603.0 | 6964.4 | [6497, 7386] | 18.65% | 15.2 / 21 |
| High (P90) | `learned_alns_cp_sat` | 5 | 8603.0 | 6793.2 | [6175, 7425] | 20.71% | 15.4 / 21 |

*Honest note:* Learned contextual selection slightly outperformed classical ALNS on `base` and `high` demand scenarios while slightly trailing on `low` demand. All reported outputs represent the **best feasible schedule found** within the bounded search budget, not global optima.

---

## Remaining Limitations
- Single-scenario optimization runs (low/base/high/disrupted) are point-forecast or scenario-conditioned runs rather than full two-stage stochastic recourse optimization across scenarios simultaneously.
- Time discretization uses 3-hour buckets (`time_bucket_hours = 3`), rounding travel and handling durations to bucket multiples.
- Determinism is enforced via fixed random seeds and single-worker CP-SAT (`num_search_workers = 1`), though tight wall-clock limits can still introduce minor solver timing sensitivity across machines.
