import React, { useCallback, useEffect, useState } from 'react';
import { api } from './api';
import { DiagnosticsView } from './components/DiagnosticsView';
import { PlanResultsView } from './components/PlanResultsView';
import { SetupForecastView } from './components/SetupForecastView';
import type {
  BenchmarkResponse,
  DiagnosticsPayload,
  ExperimentRequestPayload,
  ExperimentResult,
  MetaResponse,
  SavedRunSummary,
} from './types';

type TabId = 'results' | 'setup' | 'diagnostics';

const STAGES = [
  'Preparing instance…',
  'Forecasting demand scenarios…',
  'Optimising (ALNS + CP-SAT)…',
  'Validating whole schedule…',
];

export default function App() {
  const [activeTab, setActiveTab] = useState<TabId>('results');
  const [meta, setMeta] = useState<MetaResponse | null>(null);
  const [runs, setRuns] = useState<SavedRunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string>('');
  const [result, setResult] = useState<ExperimentResult | null>(null);
  const [diagnostics, setDiagnostics] = useState<DiagnosticsPayload | null>(null);
  const [benchmark, setBenchmark] = useState<BenchmarkResponse | null>(null);

  const [loadingRun, setLoadingRun] = useState(false);
  const [running, setRunning] = useState(false);
  const [stageIdx, setStageIdx] = useState(0);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadRunById = useCallback(async (runId: string) => {
    if (!runId) return;
    setLoadingRun(true);
    setErrorMsg(null);
    try {
      const [res, diag] = await Promise.all([
        api.getExperiment(runId),
        api.getDiagnostics(runId),
      ]);
      setResult(res);
      setDiagnostics(diag);
      setSelectedRunId(runId);
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : 'Failed to load run');
    } finally {
      setLoadingRun(false);
    }
  }, []);

  useEffect(() => {
    let mounted = true;
    Promise.all([api.getMeta(), api.listExperiments(), api.getLatestBenchmark()])
      .then(([m, list, bench]) => {
        if (!mounted) return;
        setMeta(m);
        setRuns(list);
        setBenchmark(bench);
        if (list.length > 0) {
          void loadRunById(list[0].run_id);
        }
      })
      .catch((err: unknown) => {
        if (mounted) {
          setErrorMsg(err instanceof Error ? err.message : 'Failed to connect to scheduler API');
        }
      });
    return () => {
      mounted = false;
    };
  }, [loadRunById]);

  // Coarse stage progress indicator while a live run executes (never per-iteration spam)
  useEffect(() => {
    if (!running) {
      setStageIdx(0);
      return;
    }
    const timer = window.setInterval(() => {
      setStageIdx((prev) => (prev < STAGES.length - 1 ? prev + 1 : prev));
    }, 600);
    return () => window.clearInterval(timer);
  }, [running]);

  const handleRunExperiment = async (payload: ExperimentRequestPayload) => {
    setRunning(true);
    setErrorMsg(null);
    setStageIdx(0);
    try {
      const res = await api.runExperiment(payload);
      const [diag, list] = await Promise.all([
        api.getDiagnostics(res.run_id),
        api.listExperiments(),
      ]);
      setResult(res);
      setDiagnostics(diag);
      setRuns(list);
      setSelectedRunId(res.run_id);
      setActiveTab('results');
    } catch (err: unknown) {
      setErrorMsg(err instanceof Error ? err.message : 'Experiment failed');
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Calm Top Navigation Bar */}
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto max-w-7xl px-4 py-3.5 sm:px-6">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h1 className="text-base font-semibold tracking-tight text-slate-900">
                Railway Freight Rake Scheduling
              </h1>
              <p className="text-xs text-slate-500">
                Synthetic-data research demonstrator · ALNS + OR-Tools CP-SAT + Independent
                Feasibility Validator
              </p>
            </div>

            <div className="flex items-center gap-2">
              <label htmlFor="run-picker" className="text-xs font-medium text-slate-600">
                Saved Run:
              </label>
              <select
                id="run-picker"
                value={selectedRunId}
                onChange={(e) => void loadRunById(e.target.value)}
                disabled={runs.length === 0 || running}
                className="max-w-xs rounded-md border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs text-slate-800"
              >
                {runs.length === 0 ? (
                  <option value="">No runs saved yet</option>
                ) : (
                  runs.map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {r.instance_id} | {r.scenario} | {r.method === 'learned_alns_cp_sat' ? 'learned' : 'classical'} | s{r.seed} (C={r.best_cost?.toFixed(0) ?? '—'})
                    </option>
                  ))
                )}
              </select>
            </div>
          </div>

          {/* Three Separated Navigation Tabs */}
          <nav className="mt-3.5 flex gap-6 border-t border-slate-100 pt-2.5" aria-label="Primary">
            {(
              [
                ['results', 'Plan / Results'],
                ['setup', 'Experiment Setup / Forecast'],
                ['diagnostics', 'Diagnostics / Research'],
              ] as const
            ).map(([tabId, label]) => {
              const active = activeTab === tabId;
              return (
                <button
                  key={tabId}
                  type="button"
                  onClick={() => setActiveTab(tabId)}
                  className={`border-b-2 pb-1.5 text-sm font-medium transition-colors ${active
                      ? 'border-slate-900 text-slate-900'
                      : 'border-transparent text-slate-500 hover:text-slate-800'
                    }`}
                >
                  {label}
                </button>
              );
            })}
          </nav>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
        {activeTab === 'results' && (
          <PlanResultsView
            result={result}
            loading={loadingRun}
            onGoToSetup={() => setActiveTab('setup')}
          />
        )}
        {activeTab === 'setup' && (
          <SetupForecastView
            meta={meta}
            running={running}
            stageLabel={STAGES[stageIdx]}
            errorMsg={errorMsg}
            onRun={handleRunExperiment}
          />
        )}
        {activeTab === 'diagnostics' && (
          <DiagnosticsView
            result={result}
            diagnostics={diagnostics}
            benchmark={benchmark}
            loading={loadingRun}
          />
        )}
      </main>
    </div>
  );
}
