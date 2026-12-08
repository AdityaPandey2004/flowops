import { useEffect, useState } from "react";

const HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"] as const;

const CONDITION_OPERATORS = [
  { value: "eq", label: "equals (eq)" },
  { value: "neq", label: "not equals (neq)" },
  { value: "gt", label: "greater than (gt)" },
  { value: "lt", label: "less than (lt)" },
  { value: "gte", label: "greater or equal (gte)" },
  { value: "lte", label: "less or equal (lte)" },
  { value: "contains", label: "contains" },
  { value: "truthy", label: "is truthy" },
  { value: "falsy", label: "is falsy" },
] as const;

export interface NodeConfigFormProps {
  nodeId: string;
  kind: "trigger" | "http" | "ai" | "condition" | "delay";
  config: Record<string, unknown> | undefined;
  hasMultipleInputs: boolean;
  onChange: (nextConfig: Record<string, unknown>) => void;
}

function formatJsonField(value: unknown): string {
  if (value === undefined) return "";
  try {
    return JSON.stringify(value, null, 2);
  } catch {
    return "";
  }
}

function parseScalarOrJson(raw: string): unknown {
  const trimmed = raw.trim();
  if (trimmed === "") return "";
  if (trimmed === "true") return true;
  if (trimmed === "false") return false;
  if (trimmed === "null") return null;
  if (!Number.isNaN(Number(trimmed)) && /^-?\d+(\.\d+)?$/.test(trimmed)) {
    return Number(trimmed);
  }
  if (
    (trimmed.startsWith("{") && trimmed.endsWith("}")) ||
    (trimmed.startsWith("[") && trimmed.endsWith("]")) ||
    (trimmed.startsWith('"') && trimmed.endsWith('"'))
  ) {
    try {
      return JSON.parse(trimmed);
    } catch {
      return raw;
    }
  }
  return raw;
}

function formatRightInput(value: unknown): string {
  if (value === undefined) return "";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

export function NodeConfigForm({
  nodeId,
  kind,
  config,
  hasMultipleInputs,
  onChange,
}: NodeConfigFormProps) {
  const current = config ?? {};

  const [headersText, setHeadersText] = useState(() =>
    formatJsonField(current.headers)
  );
  const [headersError, setHeadersError] = useState<string | null>(null);

  const [bodyText, setBodyText] = useState(() =>
    formatJsonField(current.body ?? current.json)
  );
  const [bodyError, setBodyError] = useState<string | null>(null);

  useEffect(() => {
    const cfg = config ?? {};
    setHeadersText(formatJsonField(cfg.headers));
    setHeadersError(null);
    setBodyText(formatJsonField(cfg.body ?? cfg.json));
    setBodyError(null);
  }, [nodeId]);

  const updateField = (key: string, value: unknown) => {
    const next: Record<string, unknown> = { ...current };
    if (value === undefined || value === "") {
      delete next[key];
    } else {
      next[key] = value;
    }
    onChange(next);
  };

  const handleHeadersChange = (raw: string) => {
    setHeadersText(raw);
    const trimmed = raw.trim();
    if (!trimmed) {
      setHeadersError(null);
      updateField("headers", undefined);
      return;
    }
    try {
      const parsed = JSON.parse(trimmed);
      if (
        typeof parsed !== "object" ||
        parsed === null ||
        Array.isArray(parsed) ||
        !Object.values(parsed).every((v) => typeof v === "string")
      ) {
        setHeadersError("Headers must be a JSON object of string values.");
        return;
      }
      setHeadersError(null);
      updateField("headers", parsed);
    } catch {
      setHeadersError("Invalid JSON in headers.");
    }
  };

  const handleBodyChange = (raw: string) => {
    setBodyText(raw);
    const trimmed = raw.trim();
    if (!trimmed) {
      setBodyError(null);
      const next = { ...current };
      delete next.body;
      delete next.json;
      onChange(next);
      return;
    }
    try {
      const parsed = JSON.parse(trimmed);
      setBodyError(null);
      const next = { ...current };
      delete next.json;
      next.body = parsed;
      onChange(next);
    } catch {
      setBodyError("Invalid JSON in request body.");
    }
  };

  return (
    <div className="node-config-form">
      {kind === "trigger" && (
        <p className="inspector-note">
          Triggers start the workflow. Provide optional JSON trigger input when
          you click <strong>Run workflow</strong>.
        </p>
      )}

      {kind === "http" && (
        <>
          <label className="field-label" htmlFor="http-method">
            Method
          </label>
          <select
            id="http-method"
            className="input"
            value={String(current.method ?? "GET").toUpperCase()}
            onChange={(event) => updateField("method", event.target.value)}
          >
            {HTTP_METHODS.map((method) => (
              <option key={method} value={method}>
                {method}
              </option>
            ))}
          </select>

          <label className="field-label" htmlFor="http-url">
            URL
          </label>
          <input
            id="http-url"
            type="url"
            className="input"
            placeholder="https://api.example.com/resource"
            value={typeof current.url === "string" ? current.url : ""}
            onChange={(event) => updateField("url", event.target.value)}
          />

          <label className="field-label" htmlFor="http-headers">
            Headers (JSON)
          </label>
          <textarea
            id="http-headers"
            className="textarea mono"
            rows={3}
            placeholder='{"Content-Type": "application/json"}'
            value={headersText}
            onChange={(event) => handleHeadersChange(event.target.value)}
          />
          {headersError && (
            <p className="field-error" role="alert">
              {headersError}
            </p>
          )}

          <label className="field-label" htmlFor="http-body">
            Request body (JSON)
          </label>
          <textarea
            id="http-body"
            className="textarea mono"
            rows={3}
            placeholder='{"key": "value"}'
            value={bodyText}
            onChange={(event) => handleBodyChange(event.target.value)}
          />
          {bodyError && (
            <p className="field-error" role="alert">
              {bodyError}
            </p>
          )}

          <div className="field-row">
            <div>
              <label className="field-label" htmlFor="http-timeout">
                Timeout (s)
              </label>
              <input
                id="http-timeout"
                type="number"
                className="input"
                min={0.5}
                max={30}
                step={0.5}
                value={
                  typeof current.timeout_seconds === "number"
                    ? current.timeout_seconds
                    : 10
                }
                onChange={(event) => {
                  const val = Number(event.target.value);
                  updateField(
                    "timeout_seconds",
                    Number.isFinite(val) ? val : undefined
                  );
                }}
              />
            </div>

            <div>
              <label className="field-label" htmlFor="http-retries">
                Max retries (0–3)
              </label>
              <input
                id="http-retries"
                type="number"
                className="input"
                min={0}
                max={3}
                step={1}
                value={
                  typeof current.max_retries === "number"
                    ? current.max_retries
                    : 0
                }
                onChange={(event) => {
                  const val = Number.parseInt(event.target.value, 10);
                  updateField(
                    "max_retries",
                    Number.isFinite(val) ? Math.max(0, Math.min(3, val)) : 0
                  );
                }}
              />
            </div>
          </div>
        </>
      )}

      {kind === "ai" && (
        <>
          <label className="field-label" htmlFor="ai-prompt">
            Prompt
          </label>
          <textarea
            id="ai-prompt"
            className="textarea"
            rows={4}
            placeholder="Summarize the upstream payload..."
            value={typeof current.prompt === "string" ? current.prompt : ""}
            onChange={(event) => updateField("prompt", event.target.value)}
          />

          <label className="field-label" htmlFor="ai-model">
            Model
          </label>
          <input
            id="ai-model"
            type="text"
            className="input"
            placeholder="gemini-3.5-flash-lite"
            value={typeof current.model === "string" ? current.model : ""}
            onChange={(event) => updateField("model", event.target.value)}
          />

          <label className="field-label" htmlFor="ai-retries">
            Max retries (0–3)
          </label>
          <input
            id="ai-retries"
            type="number"
            className="input"
            min={0}
            max={3}
            step={1}
            value={
              typeof current.max_retries === "number" ? current.max_retries : 0
            }
            onChange={(event) => {
              const val = Number.parseInt(event.target.value, 10);
              updateField(
                "max_retries",
                Number.isFinite(val) ? Math.max(0, Math.min(3, val)) : 0
              );
            }}
          />
        </>
      )}

      {kind === "condition" && (
        <>
          <label className="field-label" htmlFor="cond-left">
            Left path
          </label>
          <input
            id="cond-left"
            type="text"
            className="input mono"
            placeholder="trigger.amount or upstream.node_1.status_code"
            value={
              typeof current.left === "string"
                ? current.left
                : typeof current.field === "string"
                  ? current.field
                  : ""
            }
            onChange={(event) => {
              const next = { ...current };
              delete next.field;
              if (event.target.value) {
                next.left = event.target.value;
              } else {
                delete next.left;
              }
              onChange(next);
            }}
          />

          <label className="field-label" htmlFor="cond-operator">
            Operator
          </label>
          <select
            id="cond-operator"
            className="input"
            value={
              typeof current.operator === "string" ? current.operator : "eq"
            }
            onChange={(event) => updateField("operator", event.target.value)}
          >
            {CONDITION_OPERATORS.map((op) => (
              <option key={op.value} value={op.value}>
                {op.label}
              </option>
            ))}
          </select>

          {current.operator !== "truthy" && current.operator !== "falsy" && (
            <>
              <label className="field-label" htmlFor="cond-right">
                Right value
              </label>
              <input
                id="cond-right"
                type="text"
                className="input mono"
                placeholder="100, true, or text"
                value={formatRightInput(current.right ?? current.value)}
                onChange={(event) => {
                  const next = { ...current };
                  delete next.value;
                  if (event.target.value === "") {
                    delete next.right;
                  } else {
                    next.right = parseScalarOrJson(event.target.value);
                  }
                  onChange(next);
                }}
              />
            </>
          )}
        </>
      )}

      {kind === "delay" && (
        <>
          <label className="field-label" htmlFor="delay-seconds">
            Duration (seconds, 0–30)
          </label>
          <input
            id="delay-seconds"
            type="number"
            className="input"
            min={0}
            max={30}
            step={0.5}
            value={typeof current.seconds === "number" ? current.seconds : 1}
            onChange={(event) => {
              const val = Number(event.target.value);
              updateField(
                "seconds",
                Number.isFinite(val) ? Math.max(0, Math.min(30, val)) : 0
              );
            }}
          />
        </>
      )}

      {kind !== "trigger" && hasMultipleInputs && (
        <>
          <label className="field-label" htmlFor="node-join-mode">
            Join mode (multiple inputs)
          </label>
          <select
            id="node-join-mode"
            className="input"
            value={current.join_mode === "any" ? "any" : "all"}
            onChange={(event) => updateField("join_mode", event.target.value)}
          >
            <option value="all">all (require all incoming branches)</option>
            <option value="any">any (run if any branch is active)</option>
          </select>
        </>
      )}
    </div>
  );
}
