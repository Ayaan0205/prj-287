import React, { useMemo, useState } from 'react';
import type { DemandInfo, ExperimentResult, Operation } from '../types';

interface Props {
  result: ExperimentResult | null;
  loading: boolean;
  onGoToSetup: () => void;
}

interface AllocationRow {
  rakeId: string;
  demandId: string;
  commodityClass: string;
  origin: string;
  destination: string;
  departureHour: number;
  arrivalHour: number;
  dueHour: number | null;
  latenessHours: number;
  status: string;
}

function formatNum(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return 'N/A';
  return v.toFixed(digits);
}

const OP_BADGE: Record<string, string> = {
  LOAD: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  LOADED_MOVE: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  UNLOAD: 'bg-sky-50 text-sky-700 border-sky-200',
  EMPTY_MOVE: 'bg-amber-50 text-amber-800 border-amber-200',
  WAIT: 'bg-slate-100 text-slate-600 border-slate-200',
};

export const PlanResultsView: React.FC<Props> = ({ result, loading, onGoToSetup }) => {
  const [expandedRake, setExpandedRake] = useState<string | null>(null);

  const demandMap = useMemo(() => {
    const map = new Map<string, DemandInfo>();
    if (result?.instance_summary?.demands) {
      for (const d of result.instance_summary.demands) {
        map.set(d.demand_id, d);
      }
    }
    return map;
  }, [result]);

  const allocationRows = useMemo<AllocationRow[]>(() => {
    if (!result) return [];
    const rows: AllocationRow[] = [];
    for (const rs of result.schedule) {
      const grouped = new Map<string, Operation[]>();
      for (const op of rs.operations) {
        if (op.demand_id) {
          const list = grouped.get(op.demand_id) ?? [];
          list.push(op);
          grouped.set(op.demand_id, list);
        }
      }
      for (const [did, ops] of grouped.entries()) {
        const loadOp = ops.find((o) => o.kind === 'LOAD') ?? ops[0];
        const unloadOp = ops.find((o) => o.kind === 'UNLOAD') ?? ops[ops.length - 1];
        const dInfo = demandMap.get(did);
        const due = dInfo ? dInfo.due_hour : null;
        const late = due !== null ? Math.max(0, unloadOp.end_hour - due) : 0;
        rows.push({
          rakeId: rs.rake_id,
          demandId: did,
          commodityClass: dInfo?.commodity_class ?? '—',
          origin: loadOp.origin,
          destination: unloadOp.destination,
          departureHour: loadOp.start_hour,
          arrivalHour: unloadOp.end_hour,
          dueHour: due,
          latenessHours: late,
          status: late > 0 ? `+${late}h Late` : 'On Time',
        });
      }
    }
    return rows.sort((a, b) => a.rakeId.localeCompare(b.rakeId) || a.departureHour - b.departureHour);
  }, [result, demandMap]);

  // Schematic network utilization data derived strictly from final validated schedule
  const networkStats = useMemo(() => {
    const edgeLoadedCount = new Map<string, number>();
    const edgeEmptyCount = new Map<string, number>();
    const stationActivity = new Map<string, number>();
    const unservedOriginStations = new Set<string>();

    if (result) {
      for (const rs of result.schedule) {
        for (const op of rs.operations) {
          if (op.kind === 'LOADED_MOVE' || op.kind === 'EMPTY_MOVE') {
            const key = [op.origin, op.destination].sort().join('::');
            if (op.kind === 'LOADED_MOVE') {
              edgeLoadedCount.set(key, (edgeLoadedCount.get(key) ?? 0) + 1);
            } else {
              edgeEmptyCount.set(key, (edgeEmptyCount.get(key) ?? 0) + 1);
            }
          }
          if (op.kind === 'LOAD' || op.kind === 'UNLOAD') {
            stationActivity.set(op.origin, (stationActivity.get(op.origin) ?? 0) + 1);
          }
        }
      }
      for (const u of result.unserved_demands) {
        unservedOriginStations.add(u.origin);
      }
    }
    return { edgeLoadedCount, edgeEmptyCount, stationActivity, unservedOriginStations };
  }, [result]);

  if (loading) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-10 text-center">
        <p className="text-sm font-medium text-slate-700">Loading validated scheduling plan…</p>
      </div>
    );
  }

  if (!result) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white p-10 text-center space-y-4">
        <h2 className="text-lg font-semibold text-slate-800">No Experiment Result Loaded</h2>
        <p className="text-sm text-slate-600 max-w-md mx-auto">
          Select a previously saved run from the header or configure and run a bounded scheduling
          experiment to inspect the validated best feasible rake schedule.
        </p>
        <button
          type="button"
          onClick={onGoToSetup}
          className="inline-flex items-center rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
        >
          Configure &amp; Run Experiment
        </button>
      </div>
    );
  }

  const isFeasible = result.status === 'COMPLETED' && result.feasibility.valid;
  const stationMap = new Map(
    (result.instance_summary?.stations ?? []).map((s) => [s.station_id, s]),
  );

  return (
    <div className="space-y-6">
      {/* Run Context & Feasibility Status Header */}
      <section className="rounded-lg border border-slate-200 bg-white p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2.5">
              <h2 className="text-base font-semibold text-slate-900">
                Best Feasible Schedule — {result.instance_id}
              </h2>
              {isFeasible ? (
                <span className="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-800">
                  Validated Feasible
                </span>
              ) : (
                <span className="inline-flex items-center rounded-full border border-rose-200 bg-rose-50 px-2.5 py-0.5 text-xs font-medium text-rose-800">
                  {result.status} — Validation Failed
                </span>
              )}
              <span className="inline-flex items-center rounded border border-slate-200 bg-slate-50 px-2 py-0.5 text-xs font-mono text-slate-700">
                {result.method}
              </span>
            </div>
            <p className="text-xs text-slate-500">
              Run <span className="font-mono text-slate-700">{result.run_id}</span> · Scenario:{' '}
              <span className="font-medium text-slate-700 uppercase">{result.scenario}</span> ·
              Seed: <span className="font-mono text-slate-700">{result.seed}</span> · Runtime:{' '}
              <span className="font-mono">{formatNum(result.elapsed_ms, 0)} ms</span>
            </p>
          </div>
        </div>

        {!isFeasible && (
          <div className="mt-4 rounded-md border border-rose-200 bg-rose-50 p-4 text-sm text-rose-900">
            <p className="font-semibold">Feasible plan could not be validated</p>
            <p className="mt-1 text-xs">{result.failure_reason ?? 'Constraint violation detected.'}</p>
            {result.feasibility.violations.length > 0 && (
              <ul className="mt-2 list-disc pl-5 text-xs space-y-0.5">
                {result.feasibility.violations.map((v, i) => (
                  <li key={i}>{v}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>

      {/* Four Restrained Salient Summary Figures */}
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Demands Served
          </p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">
            {result.metrics.demands_served ?? '—'}{' '}
            <span className="text-base font-normal text-slate-500">
              / {result.metrics.total_demands ?? '—'}
            </span>
          </p>
          <p className="mt-1 text-xs text-slate-500">
            rake-equivalents (initial: {result.initial_metrics?.demands_served ?? '—'}/
            {result.initial_metrics?.total_demands ?? '—'})
          </p>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Objective Improvement
          </p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">
            {result.improvement_pct !== null ? `${result.improvement_pct.toFixed(2)}%` : 'N/A'}
          </p>
          <p className="mt-1 text-xs text-slate-500">
            {formatNum(result.initial_cost, 1)} → {formatNum(result.best_cost, 1)} penalty pts
          </p>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Empty Repositioning
          </p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">
            {formatNum(result.metrics.empty_movement, 1)}{' '}
            <span className="text-sm font-normal text-slate-500">rake-h</span>
          </p>
          <p className="mt-1 text-xs text-slate-500">
            initial: {formatNum(result.initial_metrics?.empty_movement, 1)} rake-h
          </p>
        </div>

        <div className="rounded-lg border border-slate-200 bg-white p-4">
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Lateness / Detention
          </p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">
            {formatNum(result.metrics.total_lateness_hours, 1)}h{' '}
            <span className="text-sm font-normal text-slate-400">/</span>{' '}
            {formatNum(result.metrics.total_detention_hours, 1)}h
          </p>
          <p className="mt-1 text-xs text-slate-500">
            total lateness / waiting detention (rake-hours)
          </p>
        </div>
      </section>

      {/* Primary Best Feasible Schedule Table + Expandable Operation Chain */}
      <section className="rounded-lg border border-slate-200 bg-white">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-5 py-3.5">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">
              Final Freight Rake Allocations
            </h3>
            <p className="text-xs text-slate-500">
              Click any rake row to inspect its continuous spatial-temporal operation chain.
            </p>
          </div>
          <span className="text-xs text-slate-500">
            Horizon: {result.instance_summary?.horizon_hours ?? 36}h · Bucket:{' '}
            {result.instance_summary?.time_bucket_hours ?? 3}h
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2.5 text-left">Rake</th>
                <th className="px-4 py-2.5 text-left">Origin</th>
                <th className="px-4 py-2.5 text-left">Destination</th>
                <th className="px-4 py-2.5 text-left">Demand</th>
                <th className="px-4 py-2.5 text-left">Departure</th>
                <th className="px-4 py-2.5 text-left">Arrival</th>
                <th className="px-4 py-2.5 text-left">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {allocationRows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-4 py-6 text-center text-sm text-slate-500">
                    No demands were allocated in this schedule.
                  </td>
                </tr>
              ) : (
                allocationRows.map((row) => {
                  const isOpen = expandedRake === row.rakeId;
                  const rakeSched = result.schedule.find((s) => s.rake_id === row.rakeId);
                  return (
                    <React.Fragment key={`${row.rakeId}-${row.demandId}`}>
                      <tr
                        onClick={() => setExpandedRake(isOpen ? null : row.rakeId)}
                        className="cursor-pointer hover:bg-slate-50"
                      >
                        <td className="px-4 py-2.5 font-mono font-medium text-slate-900">
                          {isOpen ? '▾' : '▸'} {row.rakeId}
                        </td>
                        <td className="px-4 py-2.5 text-slate-700">{row.origin}</td>
                        <td className="px-4 py-2.5 text-slate-700">{row.destination}</td>
                        <td className="px-4 py-2.5">
                          <span className="font-mono text-slate-900">{row.demandId}</span>{' '}
                          <span className="text-xs text-slate-500">({row.commodityClass})</span>
                        </td>
                        <td className="px-4 py-2.5 font-mono text-slate-700">
                          t={row.departureHour}h
                        </td>
                        <td className="px-4 py-2.5 font-mono text-slate-700">
                          t={row.arrivalHour}h
                          {row.dueHour !== null && (
                            <span className="ml-1 text-xs text-slate-400">
                              (due {row.dueHour}h)
                            </span>
                          )}
                        </td>
                        <td className="px-4 py-2.5">
                          <span
                            className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${row.latenessHours > 0
                              ? 'bg-amber-50 text-amber-800 border border-amber-200'
                              : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                              }`}
                          >
                            {row.status}
                          </span>
                        </td>
                      </tr>
                      {isOpen && rakeSched && (
                        <tr className="bg-slate-50/70">
                          <td colSpan={7} className="px-6 py-3">
                            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-600">
                              Complete Operation Chain for {row.rakeId}
                            </p>
                            <div className="flex flex-wrap gap-2">
                              {rakeSched.operations.map((op, idx) => (
                                <div
                                  key={idx}
                                  className={`rounded border px-2.5 py-1.5 text-xs ${OP_BADGE[op.kind] ?? 'bg-white border-slate-200 text-slate-700'
                                    }`}
                                >
                                  <div className="font-semibold">
                                    {op.kind}
                                    {op.demand_id ? ` · ${op.demand_id}` : ''}
                                  </div>
                                  <div className="font-mono text-[11px]">
                                    {op.origin === op.destination
                                      ? op.origin
                                      : `${op.origin} → ${op.destination}`}{' '}
                                    ({op.start_hour}h–{op.end_hour}h)
                                  </div>
                                </div>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </section>

      {/* Unserved Demands + Transparent Cost Breakdown (2-column balanced row) */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Unserved Demands */}
        <div className="rounded-lg border border-slate-200 bg-white">
          <div className="border-b border-slate-200 px-5 py-3">
            <h3 className="text-sm font-semibold text-slate-900">
              Unserved Demands ({result.unserved_demands.length})
            </h3>
            <p className="text-xs text-slate-500">
              Explicitly accounted requests penalized in objective term w_u · U.
            </p>
          </div>
          <div className="p-4">
            {result.unserved_demands.length === 0 ? (
              <p className="text-sm text-emerald-700">
                All freight requests in this scenario were served within modelled constraints.
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead className="bg-slate-50 text-slate-500 uppercase">
                    <tr>
                      <th className="px-3 py-2 text-left">Demand</th>
                      <th className="px-3 py-2 text-left">OD Pair</th>
                      <th className="px-3 py-2 text-left">Window</th>
                      <th className="px-3 py-2 text-left">Class</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {result.unserved_demands.map((u) => (
                      <tr key={u.demand_id}>
                        <td className="px-3 py-2 font-mono font-medium text-slate-900">
                          {u.demand_id}
                        </td>
                        <td className="px-3 py-2 text-slate-700">
                          {u.origin} → {u.destination}
                        </td>
                        <td className="px-3 py-2 font-mono text-slate-600">
                          {u.release_hour}h – due {u.due_hour}h
                        </td>
                        <td className="px-3 py-2 text-slate-600">{u.commodity_class}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>

        {/* Before/After Shared Objective Breakdown */}
        <div className="rounded-lg border border-slate-200 bg-white">
          <div className="border-b border-slate-200 px-5 py-3">
            <h3 className="text-sm font-semibold text-slate-900">
              Objective Breakdown (Initial vs. Best Feasible)
            </h3>
            <p className="text-xs text-slate-500">
              Evaluated with identical experimental penalty weights: C = w_u U + w_l L + w_e E + w_d
              D.
            </p>
          </div>
          <div className="p-4 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-xs">
              <thead className="bg-slate-50 text-slate-500 uppercase">
                <tr>
                  <th className="px-3 py-2 text-left">Component</th>
                  <th className="px-3 py-2 text-right">Initial Feasible</th>
                  <th className="px-3 py-2 text-right">Best Feasible</th>
                  <th className="px-3 py-2 text-right">Delta</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 font-mono">
                {(
                  [
                    ['Unserved Penalty (w_u U)', 'unserved'],
                    ['Lateness Penalty (w_l L)', 'lateness'],
                    ['Empty Movement (w_e E)', 'empty'],
                    ['Waiting / Detention (w_d D)', 'detention'],
                  ] as const
                ).map(([label, key]) => {
                  const initVal = result.initial_objective_components?.[key] ?? null;
                  const bestVal = result.objective_components[key];
                  const delta =
                    initVal !== null && bestVal !== null ? bestVal - initVal : null;
                  return (
                    <tr key={key}>
                      <td className="px-3 py-2 font-sans text-slate-700">{label}</td>
                      <td className="px-3 py-2 text-right text-slate-600">
                        {formatNum(initVal, 1)}
                      </td>
                      <td className="px-3 py-2 text-right font-medium text-slate-900">
                        {formatNum(bestVal, 1)}
                      </td>
                      <td
                        className={`px-3 py-2 text-right ${delta !== null && delta < 0
                          ? 'text-emerald-700'
                          : delta !== null && delta > 0
                            ? 'text-amber-700'
                            : 'text-slate-500'
                          }`}
                      >
                        {delta !== null ? `${delta > 0 ? '+' : ''}${delta.toFixed(1)}` : '—'}
                      </td>
                    </tr>
                  );
                })}
                <tr className="bg-slate-50 font-semibold">
                  <td className="px-3 py-2.5 font-sans text-slate-900">Total Objective Cost (C)</td>
                  <td className="px-3 py-2.5 text-right text-slate-700">
                    {formatNum(result.initial_cost, 1)}
                  </td>
                  <td className="px-3 py-2.5 text-right text-slate-900">
                    {formatNum(result.best_cost, 1)}
                  </td>
                  <td className="px-3 py-2.5 text-right text-slate-900">
                    {result.improvement_pct !== null
                      ? `-${result.improvement_pct.toFixed(2)}%`
                      : 'N/A'}
                  </td>
                </tr>
              </tbody>
            </table>
            {result.improvement_note && (
              <p className="mt-2.5 text-[11px] text-slate-500">{result.improvement_note}</p>
            )}
          </div>
        </div>
      </section>

      {/* Simple Synthetic Schematic Network View */}
      {result.instance_summary && result.instance_summary.stations.length > 0 && (
        <section className="rounded-lg border border-slate-200 bg-white p-5">
          <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
            <div>
              <h3 className="text-sm font-semibold text-slate-900">
                Synthetic Corridor Schematic (Allocated Routes &amp; Bottlenecks)
              </h3>
              <p className="text-xs text-slate-500">
                Non-GIS schematic representation showing loaded section frequency, empty moves, and
                stations with unserved origin pressure.
              </p>
            </div>
            <div className="flex items-center gap-4 text-xs text-slate-600">
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-4 rounded bg-emerald-600 inline-block" /> Loaded flow
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2 w-4 rounded bg-amber-500 inline-block" /> Empty only
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="h-2.5 w-2.5 rounded-full border-2 border-rose-600 bg-rose-50 inline-block" />{' '}
                Unserved origin
              </span>
            </div>
          </div>

          <div className="w-full overflow-x-auto">
            <svg
              viewBox="0 0 1000 380"
              className="w-full max-w-4xl mx-auto h-auto rounded border border-slate-100 bg-slate-50/50"
              role="img"
              aria-label="Synthetic railway freight schematic"
            >
              {result.instance_summary.sections.map((sec) => {
                const s1 = stationMap.get(sec.from_station);
                const s2 = stationMap.get(sec.to_station);
                if (!s1 || !s2) return null;
                const x1 = s1.x * 9 + 50;
                const y1 = s1.y * 3.3 + 25;
                const x2 = s2.x * 9 + 50;
                const y2 = s2.y * 3.3 + 25;
                const key = [sec.from_station, sec.to_station].sort().join('::');
                const loaded = networkStats.edgeLoadedCount.get(key) ?? 0;
                const empty = networkStats.edgeEmptyCount.get(key) ?? 0;
                const stroke =
                  loaded > 0 ? '#059669' : empty > 0 ? '#d97706' : '#cbd5e1';
                const width = loaded > 0 ? Math.min(6, 2 + loaded * 0.9) : empty > 0 ? 2.5 : 1.5;
                return (
                  <g key={sec.section_id}>
                    <line
                      x1={x1}
                      y1={y1}
                      x2={x2}
                      y2={y2}
                      stroke={stroke}
                      strokeWidth={width}
                      strokeDasharray={loaded === 0 && empty > 0 ? '6 4' : undefined}
                      opacity={loaded > 0 || empty > 0 ? 0.9 : 0.6}
                    />
                    {(loaded > 0 || empty > 0) && (
                      <text
                        x={(x1 + x2) / 2}
                        y={(y1 + y2) / 2 - 5}
                        textAnchor="middle"
                        className="fill-slate-600 text-[10px] font-mono"
                      >
                        {loaded > 0 ? `${loaded}L` : ''}
                        {loaded > 0 && empty > 0 ? '/' : ''}
                        {empty > 0 ? `${empty}E` : ''}
                      </text>
                    )}
                  </g>
                );
              })}

              {result.instance_summary.stations.map((stn) => {
                const cx = stn.x * 9 + 50;
                const cy = stn.y * 3.3 + 25;
                const hasUnserved = networkStats.unservedOriginStations.has(stn.station_id);
                const act = networkStats.stationActivity.get(stn.station_id) ?? 0;
                return (
                  <g key={stn.station_id}>
                    <circle
                      cx={cx}
                      cy={cy}
                      r={14}
                      fill={hasUnserved ? '#fff1f2' : '#ffffff'}
                      stroke={hasUnserved ? '#e11d48' : '#334155'}
                      strokeWidth={hasUnserved ? 2.5 : 1.75}
                    />
                    <text
                      x={cx}
                      y={cy + 3.5}
                      textAnchor="middle"
                      className="fill-slate-800 text-[10px] font-mono font-semibold"
                    >
                      {act}
                    </text>
                    <text
                      x={cx}
                      y={cy + 27}
                      textAnchor="middle"
                      className="fill-slate-800 text-[11px] font-semibold"
                    >
                      {stn.station_id}
                    </text>
                    <text
                      x={cx}
                      y={cy + 40}
                      textAnchor="middle"
                      className="fill-slate-500 text-[9.5px]"
                    >
                      {stn.name}
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>
        </section>
      )}

    </div>
  );
};
