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

## Status: Phase 1 – Foundation (this slice)

What works now:

- FastAPI backend with JWT authentication (register / log in / current user)
- PostgreSQL via Docker Compose (SQLite supported for local dev and tests)
- React + Vite + TypeScript dashboard: login/register, protected overview
  shell, the 8 core modules with their roadmap phase, logout
- `GET /api/overview` returns an honest empty state (0 services / incidents /
  alerts) — no collectors are wired up yet, and no sample data is faked

Not yet built: Prometheus/monitoring (Phase 2), log intelligence (Phase 3),
incident management (Phase 4), AI RCA and Kubernetes/CI-CD (Phase 5).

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

> **RAM note:** OpenSearch, Kubernetes (Minikube) and local AI (Ollama) can
> consume considerable RAM, especially on an Intel Mac. Introduce them
> gradually in their phases instead of running everything simultaneously.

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
- PostgreSQL: `localhost:5432` (data persists in the `postgres_data` volume)

Stop with `Ctrl+C`, then `docker compose down` (add `-v` to also delete the
database volume).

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

## Tests

```bash
cd backend
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
```

Tests run against a throwaway SQLite database and cover health,
register → login → me, duplicate registration, wrong-password rejection,
and that `/api/overview` requires authentication.

Frontend production build check:

```bash
cd frontend
npm install
npm run build
```

## API (Phase 1)

| Method | Path               | Auth | Description                    |
| ------ | ------------------ | ---- | ------------------------------ |
| GET    | `/health`          | No   | Service health                 |
| POST   | `/api/auth/register` | No | Create account, returns JWT  |
| POST   | `/api/auth/login`  | No   | Log in, returns JWT            |
| GET    | `/api/auth/me`     | Yes  | Current user                   |
| GET    | `/api/overview`    | Yes  | Empty-state counts + modules   |

Passwords are hashed with PBKDF2-HMAC-SHA256 (stdlib, per-user salt);
plaintext passwords are never stored. Configuration comes from environment
variables: `DATABASE_URL`, `JWT_SECRET`, `JWT_EXPIRE_MINUTES`,
`CORS_ORIGINS` (see `.env.example`). The committed defaults are
local-development placeholders only.

Tables are created on startup for this MVP slice. **Next step:** Alembic
migrations before the schema starts evolving in Phase 2.

## Project structure

```text
opspilot-app/
├── docker-compose.yml        # db + backend + frontend
├── .env.example              # placeholder local-dev config
├── backend/
│   ├── app/
│   │   ├── main.py           # FastAPI app and routes
│   │   ├── config.py         # env-based settings
│   │   ├── database.py       # SQLAlchemy engine/session
│   │   ├── models.py         # User model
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

1. **Foundation** — React dashboard, FastAPI backend, PostgreSQL, auth ← *this slice*
2. **Monitoring** — Prometheus, Linux + Docker monitoring, threshold alerts
3. **Log intelligence** — OpenSearch, centralised ingestion, correlation-ID search
4. **Incident management** — incidents, timelines, dependency mapping, resolution tracking
5. **AI and DevOps** — Ollama, evidence-backed RCA, Docker Compose + Kubernetes deployment, CI/CD
