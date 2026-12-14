# FlowOps

**A visual workflow automation platform powered by a deterministic execution engine.**

FlowOps enables users to design, configure, and execute multi-step workflows through a visual editor. Workflows support conditional branching, HTTP requests, AI-powered analysis, delays, and external webhook triggers.

**Live Demo:** https://flowops-olive.vercel.app/
**Backend API:** https://flowops-api-7x9o.onrender.com

## Features

- **Visual Workflow Editor:** Build workflows using a node-based editor powered by React Flow.
- **Workflow Execution Engine:** Validate and execute directed acyclic graphs (DAGs) with deterministic topological ordering.
- **Conditional Branching:** Route execution through true/false branches using configurable conditions.
- **Execution History:** Persist workflow runs and individual step inputs, outputs, statuses, and errors.
- **Retry Handling:** Apply bounded retries for eligible transient failures.
- **AI Analysis:** Integrate Google Gemini into workflow execution.
- **External Webhooks:** Trigger workflows through authenticated HTTP endpoints.
- **Outbound HTTP Security:** Validate destinations, reject unsafe IP addresses, pin validated DNS results, and enforce request timeouts and response-size limits.

## Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | React, TypeScript, Vite, React Flow |
| Backend | Python, FastAPI |
| Database | PostgreSQL, SQLAlchemy, Alembic |
| AI Integration | Google Gemini API |
| Authentication | JWT |
| Deployment | Vercel, Render, Neon PostgreSQL |

## Architecture

The application consists of a React frontend and a FastAPI backend.

The backend separates responsibilities into:
- `api/` — Authentication, workflow management, run history, and webhook endpoints.
- `services/` — DAG validation, workflow execution, and webhook processing.
- `models/` — Database models for users, workflows, runs, and step runs.
- `core/` — Configuration, database connectivity, and security.

Workflow definitions are stored as nodes and edges. Before execution, the engine validates the graph and computes a deterministic execution order. Workflow runs and individual step results are persisted in PostgreSQL.

## Workflow Execution

FlowOps currently executes workflows synchronously within the FastAPI request lifecycle.

### Execution lifecycle

1. **Validation:** Checks node IDs, edge references, conditional handles, duplicate connections, self-loops, and cycles.
2. **Ordering:** Uses Kahn's topological sorting algorithm to determine a valid deterministic execution order.
3. **Persistence:** Creates workflow and step run records and tracks their execution states.
4. **Execution:** Runs eligible steps, propagates upstream outputs, and handles conditional branches and joins.
5. **Retries:** Retries eligible transient failures with bounded retry counts and delays.

### Supported node types

| Node | Description |
|---|---|
| Webhook Trigger | Starts a workflow through an external HTTP request. |
| HTTP Request | Sends outbound HTTP requests. |
| AI Analysis | Processes workflow data using Google Gemini. |
| Condition | Evaluates comparisons and routes execution through true/false branches. |
| Delay | Pauses execution for a configured duration. |

### Data flow

Each step receives an execution context containing:

- `trigger` — Original workflow input.
- `upstream` — Outputs from upstream nodes.
- `latest` — Output from the most recently executed upstream node according to execution order.

Conditional branches activate only matching true/false edges. Nodes on inactive branches are skipped.

Multi-input joins support:
- `all` — Execute only when all incoming dependencies are active.
- `any` — Execute when at least one incoming dependency is active.

## Webhook Security

Workflows can be triggered by external services using generated webhook credentials.

- Webhook secrets are stored as hashes.
- Secret verification uses constant-time comparison.
- Plaintext secrets are returned only when credentials are generated or rotated.
- Requests require the `X-FlowOps-Webhook-Secret` header.
- Request bodies are size-limited and validated as JSON objects.

## Local Development

### Prerequisites

- Python 3.11+
- Node.js and npm
- Docker and Docker Compose
- Google Gemini API key (for AI Analysis steps)

### 1. Clone the repository

```bash
git clone https://github.com/AdityaPandey2004/flowops.git
cd flowops
```

### 2. Configure the backend

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
cp .env.example .env
```

Configure the environment variables in `.env`:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | PostgreSQL connection string |
| `JWT_SECRET_KEY` | Secret used for JWT signing |
| `GEMINI_API_KEY` | Google Gemini API key |
| `CORS_ORIGINS` | Comma-separated permitted frontend origins |
| `APP_ENV` | Application environment |

### 3. Start PostgreSQL

```bash
docker compose up -d
```

### 4. Apply database migrations

From the repository root:

```bash
alembic upgrade head
```

### 5. Start the backend

```bash
uvicorn app.main:app --reload --app-dir backend
```

Backend endpoints:

- API: http://localhost:8000
- Health: http://localhost:8000/health
- Interactive API documentation: http://localhost:8000/docs

### 6. Start the frontend

In a separate terminal:

```bash
cd frontend
npm install
```

Create `frontend/.env.local`:

```dotenv
VITE_API_BASE_URL=http://localhost:8000/api/v1
```

Start the development server:

```bash
npm run dev
```

Open the local URL displayed by Vite.

## API Overview

All API routes are prefixed with `/api/v1`.

| Method | Endpoint | Description |
|---|---|---|
| POST | `/auth/register` | Register a user |
| POST | `/auth/login` | Authenticate a user |
| GET | `/auth/me` | Retrieve current user |
| POST | `/workflows` | Create workflow |
| GET | `/workflows` | List workflows |
| GET | `/workflows/{id}` | Retrieve workflow |
| PUT | `/workflows/{id}` | Update workflow |
| DELETE | `/workflows/{id}` | Delete workflow |
| POST | `/workflows/{id}/run` | Execute workflow |
| GET | `/workflows/{id}/runs` | List execution history |
| GET | `/workflows/{id}/runs/{run_id}` | Retrieve run details |
| POST | `/workflows/{id}/webhook/rotate` | Generate or rotate webhook credentials |
| POST | `/webhooks/{webhook_id}` | Trigger workflow externally |

Authenticated endpoints require a bearer access token.

## Testing

Run backend tests from the repository root:

```bash
cd backend
../.venv/bin/python -m pytest -q tests
```

Build the frontend:

```bash
cd frontend
npm run build
```

## Deployment

The deployed application uses:

- **Frontend:** Vercel
- **Backend:** Render
- **Database:** Neon PostgreSQL

Configure the backend environment variables and frontend `VITE_API_BASE_URL` in their respective deployment dashboards. Apply Alembic migrations to the production database during deployment.

## Known Limitations

- Workflow execution is synchronous and runs inside the API process; there is no durable background job queue.
- Process interruption can leave an execution unfinished.
- Webhook authentication is implemented, but application-level rate limiting and replay prevention are not.
- The project is designed to demonstrate workflow execution, API security, and full-stack engineering rather than distributed production-scale orchestration.
