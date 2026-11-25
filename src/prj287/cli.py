"""Standalone CLI for running experiments, training the contextual selector, and benchmarks."""

from __future__ import annotations

import argparse
import json
import sys

from prj287.learned_selector import train_learned_selector
from prj287.models import ExperimentRequest
from prj287.runner import run_experiment, run_multiseed_benchmark


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="prj287",
        description="PRJ-287 Railway Freight Rake Scheduling MVP CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run a single bounded scheduling experiment")
    p_run.add_argument("--instance", default="demo-small", choices=["demo-small", "demo-medium", "tiny-exact"])
    p_run.add_argument("--seed", type=int, default=42)
    p_run.add_argument("--scenario", default="base", choices=["low", "base", "high", "disrupted"])
    p_run.add_argument("--mode", default="classical", choices=["classical", "learned"])
    p_run.add_argument("--iterations", type=int, default=60)
    p_run.add_argument("--time-limit", type=float, default=15.0)
    p_run.add_argument("--cpsat-limit", type=float, default=1.5)

    p_train = sub.add_parser("train-selector", help="Collect ALNS experiences and train sklearn selector")
    p_train.add_argument("--iterations-per-seed", type=int, default=35)

    p_bench = sub.add_parser("benchmark", help="Run multi-seed fair comparison benchmark (JSON + CSV)")
    p_bench.add_argument("--instance", default="demo-small")
    p_bench.add_argument("--seeds", default="42,7,19,31,55")
    p_bench.add_argument("--scenarios", default="base,low,high")
    p_bench.add_argument("--iterations", type=int, default=50)
    p_bench.add_argument("--time-limit", type=float, default=15.0)

    args = parser.parse_args(argv)

    if args.command == "run":
        req = ExperimentRequest(
            instance_id=args.instance,
            seed=args.seed,
            scenario=args.scenario,
            mode=args.mode,
            iterations=args.iterations,
            time_limit_s=args.time_limit,
            cpsat_time_limit_s=args.cpsat_limit,
        )
        res, diag = run_experiment(req, persist=True)
        print(
            json.dumps(
                {
                    "run_id": res.run_id,
                    "status": res.status,
                    "valid": res.feasibility.valid,
                    "method": res.method,
                    "scenario": res.scenario,
                    "initial_cost": res.initial_cost,
                    "best_cost": res.best_cost,
                    "improvement_pct": res.improvement_pct,
                    "metrics": res.metrics.model_dump(),
                    "elapsed_ms": res.elapsed_ms,
                    "operator_counts": diag.operator_counts,
                },
                indent=2,
            )
        )
        return 0 if res.feasibility.valid else 1

    if args.command == "train-selector":
        meta = train_learned_selector(iterations_per_seed=args.iterations_per_seed)
        print(json.dumps(meta, indent=2))
        return 0

    if args.command == "benchmark":
        seeds = [int(s.strip()) for s in args.seeds.split(",") if s.strip()]
        scenarios = [s.strip() for s in args.scenarios.split(",") if s.strip()]
        summary = run_multiseed_benchmark(
            instance_id=args.instance,
            seeds=seeds,
            scenarios=scenarios,
            iterations=args.iterations,
            time_limit_s=args.time_limit,
        )
        print(json.dumps(summary["aggregates"], indent=2))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
