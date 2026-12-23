# OpsPilot

A centralised observability platform that monitors infrastructure, detects
failures, correlates logs and alerts, investigates incidents and suggests
root causes.

**Differentiator — cross-service incident correlation.** When, say, a payment
API returns HTTP 504, OpsPilot should identify the failed request, extract
its correlation ID, find the associated logs across services, check the
relevant infrastructure metrics, map downstream dependencies, build an
incident timeline, and suggest the most likely root cause with supporting
evidence.

## Status: Phase 4 – Incident management (this slice)

Phases 1 (Foundation), 2 (Monitoring) and 3 (Log intelligence) are
complete and verified end to end in GitHub Actions CI: backend tests,
frontend build, and a Docker Compose smoke test against PostgreSQL +
the monitoring/log stack.

What works now:

- FastAPI backend with JWT authentication (register / log in / current user)
- PostgreSQL via Docker Compose (SQLite supported for local dev and tests)
- React + Vite + TypeScript dashboard: login/register, protected overview,
  the 8 core modules with their roadmap phase, logout
- **Prometheus monitoring**: the backend exposes its own metrics at
  `GET /metrics` (HTTP request count/latency by route and status, plus
  process metrics); Prometheus scrapes the backend, node-exporter (Linux
  host CPU/memory/disk) and cAdvisor (per-container CPU/memory)
- `GET /api/monitoring/summary` (authenticated) reads Prometheus and returns
  host usage, scrape-target health, top containers and threshold alerts
  evaluated by OpsPilot itself (CPU > 80%, memory > 85%, disk > 90%, any
  target down). The same thresholds exist as Prometheus alert rules in
  `monitoring/prometheus/alerts.yml`
- The dashboard shows host metric bars, active alerts, scrape targets and a
  containers table, with a manual Refresh button
- Grafana at <http://localhost:3000> with Prometheus provisioned as the
  default datasource
- Honest degradation: if Prometheus is unreachable, the summary returns
  `available: false` with a reason and the dashboard shows an unavailable
  state — numbers are never faked
- **Log intelligence**: OpenSearch (single node, daily
  `opspilot-logs-YYYY.MM.DD` indices with explicit mappings) stores
  centralised logs. Every backend request carries a correlation ID
  (accepted from `X-Correlation-ID` or generated, echoed on the response),
  emits a structured JSON log line, and ships it to OpenSearch
  best-effort without ever blocking the request
- `POST /api/logs/ingest` accepts one entry or a batch from any service;
  `GET /api/logs/search` filters by text/service/level/correlation ID;
  `GET /api/logs/correlation/{id}` reconstructs the cross-service
  timeline (ordered entries, services involved, error/warning counts,
  span). If OpenSearch is down, reads report `available: false` and
  writes return an honest 503 — stored data is never pretended
- `POST /api/logs/demo-scenario` seeds the payment API 504 walkthrough
  (api-gateway → payment-api → order-service → database timeout) under one
  correlation ID, clearly marked `metadata.demo=true`, for interviews
- The dashboard's Logs explorer searches/filters logs, opens correlation
  timelines, and runs the demo with one click
- **Incident management**: incidents are real database rows with severity
  (critical/high/medium/low), status (open → acknowledged → resolved,
  reopenable), source (manual/alert/correlation/demo), affected service,
  optional correlation ID and owner. Every lifecycle change — creation,
  acknowledgement, assignment, notes, resolution, notifications —
  appends an event, so each incident has an audit timeline. Resolving
  records `resolved_at` + resolution text; reopening clears both
- Incidents can be created manually, from a Phase 3 correlation timeline
  (`POST /api/incidents/from-correlation` — services, error count and
  first error land in the description, severity from error presence;
  honest 503 if OpenSearch is down, 404 if the ID has no entries), or
  from a Phase 2 threshold alert (`POST /api/incidents/from-alert`)
- `GET /api/incidents/stats` reports counts by status/severity, open
  criticals and mean time to resolve (null until something is resolved)
- **Service dependency mapping**: directed edges (`service → depends_on`,
  kind http/database/cache/queue/other) with a graph API whose nodes are
  every service in the edges or in incidents; the dashboard renders a
  layered SVG graph plus an edge list
- `POST /api/incidents/demo` is the interview walkthrough: it seeds the
  demo dependency chain (api-gateway → payment-api → order-service →
  postgres, payment-api → redis) and, when OpenSearch is reachable, the
  labelled payment 504 logs, then opens a critical incident linked to
  that correlation ID. Without OpenSearch it still creates the incident
  and says plainly that no logs were seeded
- **Notifications (minimal)**: incident created/resolved appends a
  `notification` timeline event and, if `NOTIFICATION_WEBHOOK_URL` is
  set, POSTs a JSON payload there best-effort (failures recorded on the
  timeline, never failing the request)
- The dashboard's Incidents panel shows stats (incl. MTTR), the incident
  list with severity/status badges, a create form, click-through detail
  with timeline, acknowledge/resolve/reopen, notes and owner assignment

Not yet built: AI RCA and Kubernetes/CI-CD (Phase 5). Database
monitoring (a PostgreSQL exporter) is also still to come, so that module
remains "planned". Email/SMTP notifications and Alertmanager routing are
future work — the webhook hook above is the current, honest extent of
the notification engine. The Phase 5 RCA will build on the Phase 3
correlation timeline and Phase 4 incidents: failed request → correlation
ID → cross-service logs → metrics → dependency graph → evidence-backed
root cause.

## Architecture

```text
       INFRASTRUCTURE            DATA COLLECTION         OPSPILOT BACKEND
       Linux Servers      ──►    Prometheus       ──►    FastAPI
       Docker Containers         Exporters               Alert Engine
       Kubernetes                Log Collectors          Correlation Engine
       Databases                                         Incident Manager
       Applications                                      AI RCA Engine
                                                                │
       REACT DASHBOARD           DATA STORAGE                   ▼
       Infrastructure Health ◄── PostgreSQL / OpenSearch / Prometheus
       Logs Explorer
       Incident Timeline
       RCA Reports
```

Zero-cost stack: React + Vite, Python FastAPI, PostgreSQL, Prometheus,
Grafana, OpenSearch, Docker, Minikube, Ollama, GitHub Actions, Terraform.

> **RAM note:** Prometheus, Grafana, node-exporter and cAdvisor add a few
> hundred MB on top of Phase 1. OpenSearch is the heavy one: heap is capped
> at 512 MB in Compose, but expect roughly 1–1.5 GB total for the service,
> and it can take 30–60 s to become ready. Kubernetes (Minikube) and local
> AI (Ollama) will add more. Introduce them gradually, especially on an
> Intel Mac, instead of running everything simultaneously. The backend
> never waits for OpenSearch health, so a slow or failed OpenSearch cannot
> block the rest of the stack — log APIs just report unavailable/503.
>
> **OpenSearch security warning:** the Compose OpenSearch runs with its
> security plugin **disabled** (`DISABLE_SECURITY_PLUGIN=true`) for local
> development only. Anyone who can reach port 9200 has full access to the
> logs. Never run this configuration anywhere shared or in production;
> enable security, TLS and authentication first.
>
> **cAdvisor / Mac caveat:** cAdvisor needs privileged access and host
> mounts (`/`, `/sys`, `/var/lib/docker`, …) to read container stats. On a
> Linux host it monitors real containers. On Docker Desktop for Mac/Windows
> everything runs inside a Linux VM, so node-exporter reports the VM's
> CPU/memory/disk (not macOS itself) and cAdvisor may fail to start or see
> only VM-level data depending on the Docker Desktop version. That is
> expected: nothing else depends on cAdvisor being healthy, the rest of the
> stack still runs, and Prometheus simply reports the `cadvisor` target as
> down (which OpsPilot surfaces as a TargetDown alert).

## Prerequisites (Intel Mac)

- Docker Desktop for Mac (Intel build) — for the Compose route, **or**
- Python 3.12+ and Node.js 20+ — for running without Docker
- Git

## Run with Docker Compose

```bash
cp .env.example .env   # then edit .env: set a real JWT_SECRET
docker compose up --build
```

- Frontend: <http://localhost:8080>
- Backend API: <http://localhost:8000> (interactive docs at `/docs`)
- Health check: <http://localhost:8000/health>
- Backend metrics: <http://localhost:8000/metrics> (Prometheus format;
  unauthenticated so Prometheus can scrape it — keep the backend port on a
  trusted network only)
- Prometheus: <http://localhost:9090> (scrape targets at `/targets`, alert
  rules at `/alerts`)
- Grafana: <http://localhost:3000> (log in with `GRAFANA_ADMIN_USER` /
  `GRAFANA_ADMIN_PASSWORD` from `.env`; Prometheus datasource is provisioned
  automatically)
- OpenSearch: <http://localhost:9200> (dev-only, security disabled — see
  the warning above; indices are `opspilot-logs-YYYY.MM.DD`)
- node-exporter: <http://localhost:9100/metrics>
- cAdvisor: <http://localhost:8081>
- PostgreSQL: `localhost:5432` (data persists in the `postgres_data` volume;
  Prometheus/Grafana/OpenSearch data persist in their named volumes)

Host CPU/container values use `rate(...[2m])`, so they can show "no data
yet" for the first minute after startup while Prometheus collects samples.

Stop with `Ctrl+C`, then `docker compose down` (add `-v` to also delete the
volumes).

## Run without Docker

Backend (SQLite, no PostgreSQL needed):

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
DATABASE_URL=sqlite:///./opspilot.db JWT_SECRET=dev-only-change-me \
  uvicorn app.main:app --reload --port 8000
```

Frontend (in a second terminal):

```bash
cd frontend
npm install
npm run dev   # http://localhost:5173
```

The frontend calls `VITE_API_URL` (default `http://localhost:8000`). To point
it elsewhere: `VITE_API_URL=http://localhost:9000 npm run dev`.

Without Docker there is no Prometheus or OpenSearch, so the dashboard's
monitoring and logs panels show the honest "unavailable" state — the
incidents panel works fully against SQLite, and the demo incident still
creates (it just reports that no demo logs were seeded). The
backend looks for Prometheus at `PROMETHEUS_URL`, default
`http://prometheus:9090`, and OpenSearch at `OPENSEARCH_URL`, default
`http://opensearch:9200`). Point those at reachable instances to light the
panels up. Correlation IDs and structured JSON request logs work either
way; set `LOG_SHIPPING_ENABLED=false` to stop best-effort log shipping.

## Tests

```bash
cd backend
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
```

Tests run against a throwaway SQLite database and cover health,
register → login → me, duplicate registration, wrong-password rejection,
`/api/overview` authentication, `/metrics` exposition, threshold-alert
evaluation, Prometheus response parsing (mock transport), the monitoring
summary's graceful "unavailable" behaviour, correlation-ID middleware,
ingest validation, timeline aggregation, log search/correlation
degradation, the demo scenario against a fake OpenSearch transport,
incident lifecycle/timeline events, resolve/reopen rules, stats + MTTR
with controlled timestamps, dependency CRUD + graph, incidents from
correlation/alert, the demo incident with and without OpenSearch, and
notification-webhook failure recording.
GitHub Actions CI additionally runs the full Docker Compose stack
(including Prometheus, node-exporter, cAdvisor, Grafana and OpenSearch)
as a smoke test. Note the CI smoke test does not wait for OpenSearch
health, by design.

Frontend production build check:

```bash
cd frontend
npm install
npm run build
```

## API (Phase 4)

| Method | Path                      | Auth | Description                              |
| ------ | ------------------------- | ---- | ---------------------------------------- |
| GET    | `/health`                 | No   | Service health                           |
| GET    | `/metrics`                | No   | Prometheus metrics for the backend       |
| POST   | `/api/auth/register`      | No   | Create account, returns JWT              |
| POST   | `/api/auth/login`         | No   | Log in, returns JWT                      |
| GET    | `/api/auth/me`            | Yes  | Current user                             |
| GET    | `/api/overview`           | Yes  | Targets-up / alert counts + modules      |
| GET    | `/api/monitoring/summary` | Yes  | Host, targets, containers, alerts        |
| POST   | `/api/logs/ingest`        | Yes  | Ingest one log entry or a batch          |
| GET    | `/api/logs/search`        | Yes  | Search logs (q/service/level/correlation)|
| GET    | `/api/logs/correlation/{id}` | Yes | Cross-service timeline for a correlation ID |
| POST   | `/api/logs/demo-scenario` | Yes  | Seed the labelled payment 504 demo       |
| POST   | `/api/incidents`          | Yes  | Create an incident                       |
| GET    | `/api/incidents`          | Yes  | List/filter incidents (status/severity/service) |
| GET    | `/api/incidents/stats`    | Yes  | Counts by status/severity + MTTR         |
| POST   | `/api/incidents/from-correlation` | Yes | Incident from a correlation timeline |
| POST   | `/api/incidents/from-alert` | Yes | Incident from a threshold alert        |
| POST   | `/api/incidents/demo`     | Yes  | Demo: dependency chain + payment 504 incident |
| GET    | `/api/incidents/{id}`     | Yes  | Detail + timeline + linked log summary   |
| PATCH  | `/api/incidents/{id}`     | Yes  | Status/severity/owner/resolution updates |
| POST   | `/api/incidents/{id}/notes` | Yes | Append a timeline note                 |
| POST   | `/api/services/dependencies` | Yes | Add a dependency edge                 |
| GET    | `/api/services/graph`     | Yes  | Service graph nodes + edges              |
| DELETE | `/api/services/dependencies/{id}` | Yes | Remove a dependency edge         |

Passwords are hashed with PBKDF2-HMAC-SHA256 (stdlib, per-user salt);
plaintext passwords are never stored. Configuration comes from environment
variables: `DATABASE_URL`, `JWT_SECRET`, `JWT_EXPIRE_MINUTES`,
`CORS_ORIGINS`, `PROMETHEUS_URL`, `OPENSEARCH_URL`,
`LOG_SHIPPING_ENABLED`, `NOTIFICATION_WEBHOOK_URL`,
`GRAFANA_ADMIN_USER`, `GRAFANA_ADMIN_PASSWORD`
(see `.env.example`). The committed defaults are local-development
placeholders only. Every response carries an `X-Correlation-ID` header;
send one on requests to trace a call across services.

Tables are created on startup for this MVP slice (`create_all` — new
tables appear automatically, but column changes to existing tables do
not). **Migration debt:** introduce Alembic before the schema evolves
further; Phase 4 added `incidents`, `incident_events` and
`service_dependencies` tables, which `create_all` handles on both fresh
and existing databases.

## Project structure

```text
opspilot-app/
├── docker-compose.yml        # db + backend + frontend + monitoring + OpenSearch
├── .env.example              # placeholder local-dev config
├── monitoring/
│   ├── prometheus/
│   │   ├── prometheus.yml    # scrape jobs: backend, node-exporter, cAdvisor
│   │   └── alerts.yml        # threshold alert rules
│   └── grafana/provisioning/ # Prometheus datasource, auto-provisioned
├── backend/
│   ├── app/
│   │   ├── main.py           # FastAPI app and routes
│   │   ├── incidents.py      # incident lifecycle, timeline, graph, notifications
│   │   ├── logs.py           # correlation IDs, structured logs, OpenSearch client
│   │   ├── config.py         # env-based settings
│   │   ├── database.py       # SQLAlchemy engine/session
│   │   ├── metrics.py        # /metrics exposition + request middleware
│   │   ├── models.py         # User, Incident, IncidentEvent, ServiceDependency
│   │   ├── monitoring.py     # Prometheus client + threshold alerts
│   │   ├── schemas.py        # request/response models
│   │   └── security.py       # PBKDF2 hashing + JWT
│   ├── tests/                # pytest suite
│   ├── requirements.txt
│   └── Dockerfile
└── frontend/
    ├── src/
    │   ├── App.tsx           # auth screens + dashboard shell
    │   ├── api.ts            # typed API client, token storage
    │   └── styles.css        # dark observability-console theme
    ├── package.json
    └── Dockerfile            # Vite build, served on :8080
```

## Roadmap

1. **Foundation** — React dashboard, FastAPI backend, PostgreSQL, auth ✅
2. **Monitoring** — Prometheus, Linux + Docker monitoring, threshold alerts ✅
3. **Log intelligence** — OpenSearch, centralised ingestion, correlation-ID search ✅
4. **Incident management** — incidents, timelines, dependency mapping, resolution tracking ← *this slice*
5. **AI and DevOps** — Ollama, evidence-backed RCA, Docker Compose + Kubernetes deployment, CI/CD
