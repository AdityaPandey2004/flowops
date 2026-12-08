# FlowOps

Visual workflow automation platform built with FastAPI, PostgreSQL, SQLAlchemy, and React Flow.

## Workflow Execution Engine (v1)

FlowOps v1 executes workflows **synchronously in-process** inside the FastAPI request lifecycle. There is no Celery, Redis, Kafka, or distributed worker queue in v1.

### Execution Lifecycle & State Transitions

1. **Validation & Topological Sort** (`backend/app/services/dag.py`):
   - Validates node IDs (non-empty, unique, no leading/trailing whitespace), `data.kind`, edge references, duplicate edge IDs/connections, self-loops, `condition` outgoing handles (`"true"` / `"false"`), and cycles via Kahn's algorithm.
2. **Persistence** (`backend/app/services/executor.py`):
   - `WorkflowRun`: `pending` → `running` → `completed` or `failed`
   - `StepRun`: `pending` → `running` → `completed`, `failed`, or `skipped`
   - Unexpected exceptions are caught and recorded so runs are never left stuck in `running`.
3. **Bounded Retries**:
   - Invalid node configurations (`StepConfigurationError`) and HTTP `4xx` responses are never retried.
   - Transient failures (HTTP `5xx`, network/timeout errors, AI client errors) retry up to `min(config.max_retries, 3)` times (`0` retries by default).

### Data Flow & Branching

Each executed step receives:

```json
{
  "trigger": { "amount": 250 },
  "upstream": {
    "node-1": { "status_code": 200, "body": {} }
  },
  "latest": { "status_code": 200, "body": {} }
}
```

- **Condition branching**: Only edges matching the evaluated `"true"` or `"false"` `sourceHandle` are activated; nodes on inactive branches are marked `skipped`.
- **Multi-input joins**: By default (`join_mode: "all"`), a node with multiple incoming edges executes only if all incoming edges are active; otherwise it is marked `skipped` so it never runs with incomplete inputs. Set `data.config.join_mode = "any"` to run when at least one incoming edge is active.

### Node Configuration (`data.config`)

#### 1. `trigger`
No required configuration. Passes the manual trigger `input_data` downstream.
```json
{ "label": "Webhook Trigger", "kind": "trigger" }
```

#### 2. `http`
```json
{
  "label": "Fetch User",
  "kind": "http",
  "config": {
    "method": "POST",
    "url": "https://api.example.com/events",
    "headers": { "Content-Type": "application/json" },
    "body": { "event": "started" },
    "timeout_seconds": 10,
    "max_retries": 1
  }
}
```
- `url` (required): `http://` or `https://`
- `method`: `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `HEAD` (default `GET`)
- `timeout_seconds`: `> 0` and `<= 30` (default `10`)

#### 3. `ai`
Calls Google Gemini (`google-genai`) using `GEMINI_API_KEY` from environment configuration.
```json
{
  "label": "AI Analysis",
  "kind": "ai",
  "config": {
    "prompt": "Summarize the upstream payload",
    "model": "gemini-2.5-flash",
    "max_retries": 1
  }
}
```

#### 4. `condition`
Evaluates safe, non-`eval` comparisons against dotted paths in the step input (e.g. `trigger.amount`, `upstream.http_1.status_code`).
```json
{
  "label": "High Value?",
  "kind": "condition",
  "config": {
    "left": "trigger.amount",
    "operator": "gt",
    "right": 100
  }
}
```
Supported operators: `eq`, `neq`, `gt`, `lt`, `gte`, `lte`, `contains`, `truthy`, `falsy`.

#### 5. `delay`
```json
{
  "label": "Wait",
  "kind": "delay",
  "config": {
    "seconds": 2
  }
}
```
- `seconds` (required): `0` to `30` (capped at `30` seconds in v1).

### Execution API Endpoints

All endpoints require `Authorization: Bearer <token>` and enforce workflow ownership.

- `POST /api/v1/workflows/{workflow_id}/run`
  - Optional JSON body: `{"input_data": {"amount": 250}}`
  - Returns `201 Created` with `WorkflowRunRead` (`id`, `status`, `input_data`, `step_runs`, timestamps). Returns `422` if DAG validation fails.
- `GET /api/v1/workflows/{workflow_id}/runs`
  - Lists runs for the workflow, newest first.
- `GET /api/v1/workflows/{workflow_id}/runs/{run_id}`
  - Returns a single run and its `step_runs`.

### Running Backend Tests

```bash
cd backend
../.venv/bin/python -m pytest -q tests
```
