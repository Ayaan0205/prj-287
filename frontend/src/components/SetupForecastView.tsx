import React, { useEffect, useState } from 'react';
import {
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
import type {
  ExperimentRequestPayload,
  ForecastPreviewResponse,
  MetaResponse,
} from '../types';

interface Props {
  meta: MetaResponse | null;
  running: boolean;
  stageLabel: string;
  errorMsg: string | null;
  onRun: (payload: ExperimentRequestPayload) => void;
}

export const SetupForecastView: React.FC<Props> = ({
  meta,
  running,
  stageLabel,
  errorMsg,
  onRun,
}) => {
  const [instanceId, setInstanceId] = useState('demo-small');
  const [seed, setSeed] = useState(42);
  const [scenario, setScenario] = useState('base');
  const [mode, setMode] = useState('classical');
  const [iterations, setIterations] = useState(60);
  const [timeLimitS, setTimeLimitS] = useState(15);
  const [cpsatLimitS, setCpsatLimitS] = useState(1.5);

  const [forecast, setForecast] = useState<ForecastPreviewResponse | null>(null);
  const [forecastLoading, setForecastLoading] = useState(false);
  const [forecastError, setForecastError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setForecastLoading(true);
    setForecastError(null);
    api
      .getForecastPreview(instanceId, scenario, seed)
      .then((data) => {
        if (active) setForecast(data);
      })
      .catch((err: unknown) => {
        if (active) setForecastError(err instanceof Error ? err.message : 'Forecast failed');
      })
      .finally(() => {
        if (active) setForecastLoading(false);
      });
    return () => {
      active = false;
    };
  }, [instanceId, scenario, seed]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    onRun({
      instance_id: instanceId,
      seed,
      scenario,
      mode,
      iterations,
      time_limit_s: timeLimitS,
      cpsat_time_limit_s: cpsatLimitS,
    });
  };

  const learnedActive = Boolean(meta?.learned_selector?.active);
  const learnedRoc = meta?.learned_selector?.heldout_roc_auc;

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
      {/* Experiment Configuration Form */}
      <section className="lg:col-span-5 rounded-lg border border-slate-200 bg-white p-5">
        <h2 className="text-base font-semibold text-slate-900">Experiment Configuration</h2>
        <p className="mt-1 text-xs text-slate-500">
          Configure a bounded, reproducible scheduling run. All results are computed live via ALNS +
          OR-Tools CP-SAT and independently validated.
        </p>

        <form onSubmit={handleSubmit} className="mt-5 space-y-4 text-sm">
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1" htmlFor="inst-select">
              Benchmark Instance
            </label>
            <select
              id="inst-select"
              value={instanceId}
              onChange={(e) => setInstanceId(e.target.value)}
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-slate-500 focus:outline-none"
            >
              {(meta?.instances ?? [
                { instance_id: 'demo-small', label: 'demo-small (default)', default: true },
              ]).map((inst) => (
                <option key={inst.instance_id} value={inst.instance_id}>
                  {inst.label}
                </option>
              ))}
            </select>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1" htmlFor="seed-input">
                Random Seed
              </label>
              <input
                id="seed-input"
                type="number"
                value={seed}
                onChange={(e) => setSeed(Number(e.target.value) || 0)}
                className="w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-sm text-slate-900"
              />
            </div>

            <div>
              <label
                className="block text-xs font-medium text-slate-700 mb-1"
                htmlFor="scenario-select"
              >
                Demand Scenario
              </label>
              <select
                id="scenario-select"
                value={scenario}
                onChange={(e) => setScenario(e.target.value)}
                className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
              >
                {(meta?.scenarios ?? [
                  { id: 'low', label: 'Low Demand (P10)' },
                  { id: 'base', label: 'Base Demand (P50)' },
                  { id: 'high', label: 'High Demand (P90)' },
                  { id: 'disrupted', label: 'Disrupted Corridor' },
                ]).map((sc) => (
                  <option key={sc.id} value={sc.id}>
                    {sc.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1" htmlFor="mode-select">
              Operator Selection Policy
            </label>
            <select
              id="mode-select"
              value={mode}
              onChange={(e) => setMode(e.target.value)}
              className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
            >
              {(meta?.modes ?? [
                { id: 'classical', label: 'Classical ALNS + CP-SAT' },
                { id: 'learned', label: 'Learned Contextual Selector + ALNS + CP-SAT' },
              ]).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.label}
                </option>
              ))}
            </select>
            <p className="mt-1 text-[11px] text-slate-500">
              {learnedActive
                ? `Trained scikit-learn contextual selector available (held-out seed-split ROC-AUC: ${
                    typeof learnedRoc === 'number' ? learnedRoc.toFixed(3) : 'N/A'
                  }). Not a GNN/RL model.`
                : 'Trained selector artifact not found; learned mode will cleanly fall back to classical ALNS.'}
            </p>
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1" htmlFor="iter-input">
                Max Iterations
              </label>
              <input
                id="iter-input"
                type="number"
                min={0}
                max={200}
                value={iterations}
                onChange={(e) => setIterations(Math.max(0, Math.min(200, Number(e.target.value))))}
                className="w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1" htmlFor="tl-input">
                Wall Budget (s)
              </label>
              <input
                id="tl-input"
                type="number"
                min={1}
                max={120}
                value={timeLimitS}
                onChange={(e) => setTimeLimitS(Math.max(1, Math.min(120, Number(e.target.value))))}
                className="w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-sm"
              />
            </div>
            <div>
              <label
                className="block text-xs font-medium text-slate-700 mb-1"
                htmlFor="cpsat-input"
              >
                CP-SAT / Call (s)
              </label>
              <input
                id="cpsat-input"
                type="number"
                step={0.1}
                min={0.2}
                max={10}
                value={cpsatLimitS}
                onChange={(e) =>
                  setCpsatLimitS(Math.max(0.2, Math.min(10, Number(e.target.value))))
                }
                className="w-full rounded-md border border-slate-300 px-3 py-2 font-mono text-sm"
              />
            </div>
          </div>

          {errorMsg && (
            <div className="rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-800">
              {errorMsg}
            </div>
          )}

          <div className="pt-2">
            <button
              type="submit"
              disabled={running}
              className="w-full rounded-md bg-slate-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-60"
            >
              {running ? stageLabel : 'Run Optimisation'}
            </button>
            {running && (
              <p className="mt-2 text-center text-xs text-slate-500">
                Pipeline stage: <span className="font-medium text-slate-700">{stageLabel}</span>
              </p>
            )}
          </div>
        </form>
      </section>

      {/* Probabilistic Demand Forecast & Scenario Linkage */}
      <section className="lg:col-span-7 rounded-lg border border-slate-200 bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Probabilistic Demand Forecast (P10 / P50 / P90)
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Fitted on synthetic historical demand with strict chronological train/validation split.
            </p>
          </div>
          {forecast && (
            <span className="rounded border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-mono text-slate-700">
              {forecast.summary.optimization_label}
            </span>
          )}
        </div>

        {forecastLoading && <p className="text-xs text-slate-500">Fitting quantile models…</p>}
        {forecastError && <p className="text-xs text-rose-700">{forecastError}</p>}

        {forecast && (
          <>
            <div className="grid grid-cols-3 gap-3">
              <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                <p className="text-[11px] font-medium uppercase text-slate-500">Low (P10)</p>
                <p className="mt-1 text-xl font-semibold font-mono text-slate-900">
                  {forecast.summary.p10_total_demands.toFixed(1)}
                </p>
                <p className="text-[11px] text-slate-500">rake-eq / 36h</p>
              </div>
              <div className="rounded-md border border-slate-300 bg-white p-3">
                <p className="text-[11px] font-medium uppercase text-slate-600">Expected (P50)</p>
                <p className="mt-1 text-xl font-semibold font-mono text-slate-900">
                  {forecast.summary.p50_total_demands.toFixed(1)}
                </p>
                <p className="text-[11px] text-slate-500">rake-eq / 36h</p>
              </div>
              <div className="rounded-md border border-slate-200 bg-slate-50 p-3">
                <p className="text-[11px] font-medium uppercase text-slate-500">High (P90)</p>
                <p className="mt-1 text-xl font-semibold font-mono text-slate-900">
                  {forecast.summary.p90_total_demands.toFixed(1)}
                </p>
                <p className="text-[11px] text-slate-500">rake-eq / 36h</p>
              </div>
            </div>

            <div className="rounded-md border border-slate-200 bg-slate-50/70 p-3 text-xs text-slate-700 space-y-1">
              <p>
                <span className="font-semibold">Scenario linkage:</span> Selected scenario{' '}
                <span className="font-mono uppercase">{scenario}</span> applies multiplier{' '}
                <span className="font-mono">{forecast.summary.scenario_demand_multiplier}x</span>,
                passing{' '}
                <span className="font-mono font-semibold">
                  {forecast.summary.scenario_demands_count}
                </span>{' '}
                freight requests into the time-expanded graph and ALNS + CP-SAT solver.
              </p>
              <p className="text-slate-600">
                Held-out validation ({forecast.summary.train_periods} train /{' '}
                {forecast.summary.val_periods} val periods): Pinball loss P10=
                <span className="font-mono">{forecast.summary.heldout_pinball_loss.p10}</span>,
                P50=<span className="font-mono">{forecast.summary.heldout_pinball_loss.p50}</span>,
                P90=<span className="font-mono">{forecast.summary.heldout_pinball_loss.p90}</span> ·
                Empirical P10–P90 coverage:{' '}
                <span className="font-mono font-semibold">
                  {(forecast.summary.heldout_interval_coverage_p10_p90 * 100).toFixed(1)}%
                </span>
              </p>
            </div>

            <div className="h-60 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart
                  data={forecast.validation_series}
                  margin={{ top: 8, right: 16, left: 0, bottom: 4 }}
                >
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis dataKey="period" tick={{ fontSize: 11 }} label={{ value: 'Held-out Period', position: 'insideBottomRight', offset: -2, fontSize: 11 }} />
                  <YAxis tick={{ fontSize: 11 }} />
                  <Tooltip contentStyle={{ fontSize: 12 }} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Line type="monotone" dataKey="p90" name="P90" stroke="#94a3b8" strokeDasharray="4 3" dot={false} />
                  <Line type="monotone" dataKey="p50" name="P50 Forecast" stroke="#334155" strokeWidth={2} dot={false} />
                  <Line type="monotone" dataKey="p10" name="P10" stroke="#94a3b8" strokeDasharray="4 3" dot={false} />
                  <Line type="monotone" dataKey="actual" name="Synthetic Realised" stroke="#0f766e" strokeWidth={2} dot={{ r: 2.5 }} />
                </LineChart>
              </ResponsiveContainer>
            </div>

            <p className="text-[11px] text-slate-500">{forecast.summary.synthetic_limitation_note}</p>
          </>
        )}
      </section>
    </div>
  );
};
