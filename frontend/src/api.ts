import type {
  BenchmarkResponse,
  DiagnosticsPayload,
  ExperimentRequestPayload,
  ExperimentResult,
  ForecastPreviewResponse,
  MetaResponse,
  SavedRunSummary,
} from './types';

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === 'string') {
        detail = body.detail;
      }
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getMeta: () => fetchJson<MetaResponse>('/api/meta'),
  listExperiments: () => fetchJson<SavedRunSummary[]>('/api/experiments'),
  getExperiment: (runId: string) =>
    fetchJson<ExperimentResult>(`/api/experiments/${encodeURIComponent(runId)}`),
  getDiagnostics: (runId: string) =>
    fetchJson<DiagnosticsPayload>(`/api/experiments/${encodeURIComponent(runId)}/diagnostics`),
  runExperiment: (payload: ExperimentRequestPayload) =>
    fetchJson<ExperimentResult>('/api/experiments/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  getForecastPreview: (instanceId: string, scenario: string, seed: number) =>
    fetchJson<ForecastPreviewResponse>(
      `/api/forecast/preview?instance_id=${encodeURIComponent(instanceId)}&scenario=${encodeURIComponent(scenario)}&seed=${seed}`,
    ),
  getLatestBenchmark: () => fetchJson<BenchmarkResponse>('/api/benchmarks/latest'),
  csvExportUrl: (runId: string) => `/api/experiments/${encodeURIComponent(runId)}/export.csv`,
};
