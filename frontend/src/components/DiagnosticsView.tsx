import React from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { api } from '../api';
import type { BenchmarkResponse, DiagnosticsPayload, ExperimentResult } from '../types';

interface Props {
  result: ExperimentResult | null;
  diagnostics: DiagnosticsPayload | null;
  benchmark: BenchmarkResponse | null;
  loading: boolean;
}

function downloadJson(filename: string, obj: unknown) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export const DiagnosticsView: React.FC<Props> = ({
  result,
  diagnostics,
  benchmark,
  loading,
}) => {
  if (loading) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-10 text-center text-sm text-slate-600">
        Loading diagnostics and solver traces…
      </div>
    );
  }

  if (!result || !diagnostics) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-10 text-center text-sm text-slate-600">
        Run or select an experiment to inspect ALNS iterations, CP-SAT timings, validation checks,
        and method comparisons.
      </div>
    );
  }

  const convergenceData = diagnostics.iterations.map((tr) => ({
    iteration: tr.iteration,
    best_cost: tr.best_cost,
    incumbent_cost: tr.incumbent_cost,
  }));

  const operatorData = Object.entries(diagnostics.operator_counts).map(([op, count]) => ({
    operator: op,
    count,
  }));

  return (
    <div className="space-y-6">
      {/* Header + Reproducibility Downloads */}
      <section className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-slate-200 bg-white p-5">
        <div>
          <h2 className="text-base font-semibold text-slate-900">
            Solver Diagnostics &amp; Research Details
          </h2>
          <p className="text-xs text-slate-500">
            Run <span className="font-mono text-slate-700">{diagnostics.run_id}</span> ·{' '}
            {diagnostics.iterations.length} iterations · Total CP-SAT time:{' '}
            <span className="font-mono">{diagnostics.total_cpsat_ms.toFixed(1)} ms</span> ·
            Accepted: <span className="font-mono">{diagnostics.accepted_candidates}</span> ·
            Invalid/Infeasible rejected:{' '}
            <span className="font-mono">{diagnostics.infeasible_or_invalid_candidates}</span>
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => downloadJson(`${result.run_id}_result.json`, result)}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Download Result JSON
          </button>
          <button
            type="button"
            onClick={() => downloadJson(`${result.run_id}_diagnostics.json`, diagnostics)}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Download Diagnostics JSON
          </button>
          <a
            href={api.csvExportUrl(result.run_id)}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Download Schedule CSV
          </a>
        </div>
      </section>

      {/* Convergence Plot + Operator Frequencies */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-12">
        <div className="lg:col-span-8 rounded-lg border border-slate-200 bg-white p-5">
          <h3 className="text-sm font-semibold text-slate-900 mb-1">
            ALNS Objective Convergence
          </h3>
          <p className="text-xs text-slate-500 mb-3">
            Tracks validated incumbent cost and monotonic best feasible objective across iterations.
          </p>
          <div className="h-64 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={convergenceData} margin={{ top: 8, right: 16, left: 4, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="iteration" tick={{ fontSize: 11 }} />
                <YAxis tick={{ fontSize: 11 }} />
                <Tooltip contentStyle={{ fontSize: 12 }} />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Line
                  type="stepAfter"
                  dataKey="incumbent_cost"
                  name="Current Incumbent"
                  stroke="#94a3b8"
                  strokeWidth={1.5}
                  dot={false}
                />
                <Line
                  type="stepAfter"
                  dataKey="best_cost"
                  name="Best Feasible Found"
                  stroke="#0f172a"
                  strokeWidth={2.2}
                  dot={false}
                />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="lg:col-span-4 rounded-lg border border-slate-200 bg-white p-5 space-y-4">
          <div>
            <h3 className="text-sm font-semibold text-slate-900 mb-1">Destroy Operator Counts</h3>
            <div className="h-40 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={operatorData} layout="vertical" margin={{ left: 10, right: 14 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis type="number" tick={{ fontSize: 11 }} />
                  <YAxis type="category" dataKey="operator" width={125} tick={{ fontSize: 11 }} />
                  <Tooltip contentStyle={{ fontSize: 12 }} />
                  <Bar dataKey="count" name="Invocations" fill="#334155" radius={[0, 3, 3, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="border-t border-slate-200 pt-3">
            <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-600 mb-2">
              CP-SAT Subproblem Statuses
            </h4>
            <div className="flex flex-wrap gap-2">
              {Object.entries(diagnostics.cpsat_status_counts).map(([status, cnt]) => (
                <span
                  key={status}
                  className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-mono text-slate-700"
                >
                  {status}: {cnt}
                </span>
              ))}
            </div>
            <p className="mt-2 text-[11px] text-slate-500">
              Note: OPTIMAL applies strictly to local repair subproblems, not global ALNS
              optimality.
            </p>
          </div>
        </div>
      </section>

      {/* Independent Validation Report & Learned Selector Metadata */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <div className="rounded-lg border border-slate-200 bg-white p-5">
          <h3 className="text-sm font-semibold text-slate-900 mb-2">
            Whole-Schedule Validation Report
          </h3>
          <p className="text-xs mb-3">
            Status:{' '}
            <span
              className={`font-semibold ${
                diagnostics.feasibility_report.valid ? 'text-emerald-700' : 'text-rose-700'
              }`}
            >
              {diagnostics.feasibility_report.valid ? 'VALID (0 violations)' : 'INVALID'}
            </span>
          </p>
          <div className="flex flex-wrap gap-1.5 mb-3">
            {diagnostics.feasibility_report.checked_constraints.map((c) => (
              <span
                key={c}
                className="rounded bg-slate-100 px-2 py-0.5 text-[11px] font-mono text-slate-700"
              >
                ✓ {c}
              </span>
            ))}
          </div>
          {diagnostics.feasibility_report.violations.length > 0 && (
            <ul className="list-disc pl-5 text-xs text-rose-700 space-y-1">
              {diagnostics.feasibility_report.violations.map((v, i) => (
                <li key={i}>{v}</li>
              ))}
            </ul>
          )}
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-5">
          <h3 className="text-sm font-semibold text-slate-900 mb-2">
            Objective Weights &amp; Learned Selector Audit
          </h3>
          <div className="space-y-1.5 text-xs text-slate-600">
            {Object.entries(diagnostics.objective_weights.weights).map(([k, info]) => (
              <p key={k}>
                <span className="font-mono font-semibold text-slate-800">{k}</span> ={' '}
                <span className="font-mono">{info.value}</span> ({info.units})
              </p>
            ))}
            <p className="pt-1 text-[11px] text-slate-500">
              {diagnostics.objective_weights.disclaimer}
            </p>
          </div>
          {diagnostics.learned_selector_info && (
            <div className="mt-3 rounded border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
              <p className="font-semibold text-slate-800">Learned Selector Info</p>
              <pre className="mt-1 overflow-x-auto font-mono text-[11px]">
                {JSON.stringify(diagnostics.learned_selector_info, null, 2)}
              </pre>
            </div>
          )}
        </div>
      </section>

      {/* Honest Multi-Seed Method Comparison */}
      <section className="rounded-lg border border-slate-200 bg-white p-5">
        <h3 className="text-sm font-semibold text-slate-900">
          Multi-Seed Fair Method Comparison (Classical vs. Learned ALNS)
        </h3>
        {!benchmark?.available || !benchmark.summary ? (
          <p className="mt-2 text-xs text-slate-500">
            No multi-seed benchmark artifact found yet. Execute{' '}
            <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono">
              ./scripts/run_benchmark.sh
            </code>{' '}
            to populate honest multi-seed averages and ranges.
          </p>
        ) : (
          <div className="mt-3 space-y-3">
            <p className="text-xs text-slate-500">
              Instance: <span className="font-mono">{benchmark.summary.instance_id}</span> · Seeds:{' '}
              <span className="font-mono">{benchmark.summary.seeds.join(', ')}</span> · Iterations:{' '}
              <span className="font-mono">{benchmark.summary.iterations}</span> ·{' '}
              {benchmark.summary.note}
            </p>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-xs">
                <thead className="bg-slate-50 text-slate-500 uppercase">
                  <tr>
                    <th className="px-3 py-2 text-left">Scenario</th>
                    <th className="px-3 py-2 text-left">Method</th>
                    <th className="px-3 py-2 text-right">Seeds</th>
                    <th className="px-3 py-2 text-right">Mean Initial Cost</th>
                    <th className="px-3 py-2 text-right">Mean Best Cost</th>
                    <th className="px-3 py-2 text-right">Best Cost Range</th>
                    <th className="px-3 py-2 text-right">Mean Improvement</th>
                    <th className="px-3 py-2 text-right">Mean Served</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 font-mono">
                  {benchmark.summary.aggregates.map((row, idx) => (
                    <tr key={idx}>
                      <td className="px-3 py-2 font-sans uppercase text-slate-700">
                        {row.scenario}
                      </td>
                      <td className="px-3 py-2 text-slate-800">
                        {row.methods_executed.join(', ')}
                      </td>
                      <td className="px-3 py-2 text-right">{row.n_seeds}</td>
                      <td className="px-3 py-2 text-right">
                        {row.mean_initial_cost?.toFixed(1) ?? '—'}
                      </td>
                      <td className="px-3 py-2 text-right font-semibold text-slate-900">
                        {row.mean_best_cost?.toFixed(1) ?? '—'}
                      </td>
                      <td className="px-3 py-2 text-right text-slate-600">
                        [{row.min_best_cost?.toFixed(0) ?? '—'}, {row.max_best_cost?.toFixed(0) ?? '—'}]
                      </td>
                      <td className="px-3 py-2 text-right">
                        {row.mean_improvement_pct !== null
                          ? `${row.mean_improvement_pct.toFixed(2)}%`
                          : 'N/A'}
                      </td>
                      <td className="px-3 py-2 text-right">
                        {row.mean_demands_served?.toFixed(1) ?? '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>

      {/* Iteration Trace Table */}
      <section className="rounded-lg border border-slate-200 bg-white">
        <div className="border-b border-slate-200 px-5 py-3">
          <h3 className="text-sm font-semibold text-slate-900">
            Iteration History ({diagnostics.iterations.length})
          </h3>
        </div>
        <div className="max-h-80 overflow-auto">
          <table className="min-w-full divide-y divide-slate-200 text-xs">
            <thead className="sticky top-0 bg-slate-50 text-slate-500 uppercase">
              <tr>
                <th className="px-3 py-2 text-left">Iter</th>
                <th className="px-3 py-2 text-left">Operator</th>
                <th className="px-3 py-2 text-left">Policy</th>
                <th className="px-3 py-2 text-left">CP-SAT</th>
                <th className="px-3 py-2 text-right">Time (ms)</th>
                <th className="px-3 py-2 text-left">Valid</th>
                <th className="px-3 py-2 text-right">Candidate</th>
                <th className="px-3 py-2 text-right">Best</th>
                <th className="px-3 py-2 text-left">Decision</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 font-mono">
              {diagnostics.iterations.map((tr) => (
                <tr key={tr.iteration} className={tr.improved_best ? 'bg-emerald-50/50' : ''}>
                  <td className="px-3 py-1.5">{tr.iteration}</td>
                  <td className="px-3 py-1.5">{tr.operator}</td>
                  <td className="px-3 py-1.5 font-sans text-slate-600">{tr.selector_mode}</td>
                  <td className="px-3 py-1.5">{tr.cpsat_status}</td>
                  <td className="px-3 py-1.5 text-right">{tr.cpsat_ms.toFixed(1)}</td>
                  <td className="px-3 py-1.5">{tr.candidate_valid ? 'Yes' : 'No'}</td>
                  <td className="px-3 py-1.5 text-right">
                    {tr.candidate_cost !== null ? tr.candidate_cost.toFixed(1) : '—'}
                  </td>
                  <td className="px-3 py-1.5 text-right font-semibold">
                    {tr.best_cost.toFixed(1)}
                  </td>
                  <td className="px-3 py-1.5 font-sans text-slate-600">{tr.decision_reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Raw Solver Logs */}
      <section className="rounded-lg border border-slate-200 bg-white p-5">
        <h3 className="text-sm font-semibold text-slate-900 mb-2">Solver Event Log</h3>
        <pre className="max-h-48 overflow-auto rounded bg-slate-900 p-3 text-xs font-mono text-slate-100">
          {diagnostics.logs.join('\n')}
        </pre>
      </section>
    </div>
  );
};
