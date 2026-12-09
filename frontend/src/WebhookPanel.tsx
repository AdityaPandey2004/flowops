import { useEffect, useState } from "react";

import { WEBHOOK_SECRET_HEADER, buildWebhookUrl } from "./api";

type WebhookPanelProps = {
  workflowId: number | null;
  webhookId: string | null;
  /** Plaintext secret. Only set right after a rotation, never refetched. */
  secret: string | null;
  isRotating: boolean;
  error: string | null;
  onRotate: () => void;
};

const PAYLOAD_EXAMPLE = `{
  "amount": 250,
  "source": "billing"
}`;

function CopyButton({ value, label }: { value: string; label: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");

  useEffect(() => {
    if (state === "idle") return;
    const timer = window.setTimeout(() => setState("idle"), 1800);
    return () => window.clearTimeout(timer);
  }, [state]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setState("copied");
    } catch {
      // Clipboard access needs a secure context and user permission.
      setState("failed");
    }
  };

  return (
    <button
      type="button"
      className="btn webhook-copy"
      onClick={() => void copy()}
      aria-label={`Copy ${label}`}
    >
      {state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : "Copy"}
    </button>
  );
}

export function WebhookPanel({
  workflowId,
  webhookId,
  secret,
  isRotating,
  error,
  onRotate,
}: WebhookPanelProps) {
  if (workflowId === null) {
    return (
      <div className="inspector-empty">
        <strong>Save this workflow first</strong>
        <p>Webhook credentials can only be created for a saved workflow.</p>
      </div>
    );
  }

  const url = webhookId ? buildWebhookUrl(webhookId) : null;

  return (
    <div className="webhook-panel">
      <p className="webhook-panel__intro">
        Run this workflow from another system by sending an HTTP POST to its
        webhook URL. The JSON body becomes the trigger input, so condition
        nodes can read it as <code>trigger.&lt;field&gt;</code>. Each call
        runs the last saved version and appears in Runs as a webhook run.
      </p>

      {error && (
        <div className="status-banner status-banner--error" role="alert">
          {error}
        </div>
      )}

      {url ? (
        <>
          <span className="field-label">Webhook URL</span>
          <div className="webhook-field">
            <div className="readonly">
              {url}
            </div>
            <CopyButton value={url} label="webhook URL" />
          </div>
        </>
      ) : (
        <div className="status-banner status-banner--warn">
          No webhook credentials yet. Generate them to get a URL and secret.
        </div>
      )}

      {secret && (
        <>
          <div className="status-banner status-banner--warn" role="status">
            Copy this secret now. It is shown only once and cannot be
            retrieved again.
          </div>
          <span className="field-label">Secret</span>
          <div className="webhook-field">
            <div className="readonly">
              {secret}
            </div>
            <CopyButton value={secret} label="webhook secret" />
          </div>
        </>
      )}

      <div className="webhook-actions">
        <button
          type="button"
          className={`btn ${webhookId ? "" : "btn-primary"}`.trim()}
          onClick={onRotate}
          disabled={isRotating}
        >
          {isRotating
            ? "Working..."
            : webhookId
              ? "Rotate secret"
              : "Generate credentials"}
        </button>
        {webhookId && (
          <p className="webhook-panel__note">
            Rotating creates a new secret and immediately invalidates the
            previous one. Update every caller that uses it.
          </p>
        )}
      </div>

      <hr className="rule" />

      <span className="field-label">How to call it</span>
      <p className="webhook-panel__note webhook-panel__note--first">
        Send the secret in the <code>{WEBHOOK_SECRET_HEADER}</code> header and
        a JSON object as the body (up to 256 KB). Arrays and other JSON values
        are rejected.
      </p>
      <pre className="webhook-code mono">{PAYLOAD_EXAMPLE}</pre>
    </div>
  );
}
