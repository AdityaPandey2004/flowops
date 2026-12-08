import { RefreshCw } from "lucide-react";

import type { StepRunRead, WorkflowRunRead } from "./api";

export interface RunPanelProps {
  workflowId: number | null;
  runs: WorkflowRunRead[];
  selectedRun: WorkflowRunRead | null;
  isLoadingRuns: boolean;
  isLoadingDetail: boolean;
  error: string | null;
  onRefresh: () => void;
  onSelectRun: (runId: number) => void;
}

function formatTimestamp(iso: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  } catch {
    return iso;
  }
}

function formatJson(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return String(value);
  }
}

function StepRunCard({ step }: { step: StepRunRead }) {
  return (
    <div className={`step-card step-card--${step.status}`}>
      <div className="step-card__head">
        <div className="step-card__title">
          <span className="step-card__node">{step.node_id}</span>
          <span className="tag">{step.node_type}</span>
        </div>
        <span className={`run-badge run-badge--${step.status}`}>
          {step.status}
        </span>
      </div>

      <div className="step-card__meta">
        <span>Attempt {step.attempt}</span>
        <span>
          {step.duration_ms !== null ? `${step.duration_ms} ms` : "—"}
        </span>
      </div>

      {step.error && (
        <div className="step-card__error" role="alert">
          {step.error}
        </div>
      )}

      {step.status !== "skipped" && (
        <details className="step-details">
          <summary>Input &amp; Output</summary>
          <div className="step-details__body">
            <span className="field-label">Input</span>
            <pre className="json-pre">{formatJson(step.input_data)}</pre>

            {step.output_data !== null && (
              <>
                <span className="field-label">Output</span>
                <pre className="json-pre">{formatJson(step.output_data)}</pre>
              </>
            )}
          </div>
        </details>
      )}
    </div>
  );
}

export function RunPanel({
  workflowId,
  runs,
  selectedRun,
  isLoadingRuns,
  isLoadingDetail,
  error,
  onRefresh,
  onSelectRun,
}: RunPanelProps) {
  if (workflowId === null) {
    return (
      <div className="inspector-empty">
        <strong>No saved workflow</strong>
        <p>Save this workflow first to run it and inspect run history.</p>
      </div>
    );
  }

  return (
    <div className="run-panel">
      <div className="run-panel__toolbar">
        <span className="run-panel__count">
          {runs.length} {runs.length === 1 ? "run" : "runs"}
        </span>
        <button
          type="button"
          className="icon-button"
          onClick={onRefresh}
          disabled={isLoadingRuns}
          aria-label="Refresh run history"
          title="Refresh run history"
        >
          <RefreshCw size={14} aria-hidden="true" />
        </button>
      </div>

      {error && (
        <div className="status-banner status-banner--error" role="alert">
          {error}
        </div>
      )}

      {isLoadingRuns && runs.length === 0 ? (
        <p className="run-panel__empty">Loading run history...</p>
      ) : runs.length === 0 ? (
        <div className="inspector-empty">
          <strong>No runs yet</strong>
          <p>Click Run workflow in the top bar to execute this workflow.</p>
        </div>
      ) : (
        <>
          <ul className="run-list">
            {runs.map((run) => {
              const isSelected = selectedRun?.id === run.id;
              return (
                <li key={run.id}>
                  <button
                    type="button"
                    className={`run-list-item${isSelected ? " is-selected" : ""}`}
                    onClick={() => onSelectRun(run.id)}
                  >
                    <div className="run-list-item__top">
                      <span className="run-list-item__id">Run #{run.id}</span>
                      <span className={`run-badge run-badge--${run.status}`}>
                        {run.status}
                      </span>
                    </div>
                    <div className="run-list-item__time">
                      {formatTimestamp(run.started_at ?? run.created_at)}
                    </div>
                  </button>
                </li>
              );
            })}
          </ul>

          {isLoadingDetail && (
            <p className="run-panel__empty">Loading run details...</p>
          )}

          {selectedRun && !isLoadingDetail && (
            <div className="run-detail">
              <hr className="rule" />

              <div className="run-detail__head">
                <strong>Run #{selectedRun.id}</strong>
                <span className={`run-badge run-badge--${selectedRun.status}`}>
                  {selectedRun.status}
                </span>
              </div>

              <dl className="run-meta-grid">
                <dt>Trigger</dt>
                <dd>{selectedRun.trigger_type}</dd>
                <dt>Started</dt>
                <dd>{formatTimestamp(selectedRun.started_at)}</dd>
                <dt>Finished</dt>
                <dd>{formatTimestamp(selectedRun.finished_at)}</dd>
              </dl>

              {selectedRun.error && (
                <div className="status-banner status-banner--error" role="alert">
                  {selectedRun.error}
                </div>
              )}

              <details className="step-details">
                <summary>Trigger input</summary>
                <div className="step-details__body">
                  <pre className="json-pre">
                    {formatJson(selectedRun.input_data)}
                  </pre>
                </div>
              </details>

              <div className="run-steps-head">
                Steps ({selectedRun.step_runs.length})
              </div>

              <div className="run-steps-list">
                {selectedRun.step_runs.map((step) => (
                  <StepRunCard key={step.id} step={step} />
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
