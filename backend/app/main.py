"""OpsPilot API — Phase 3 (Log intelligence) slice.

Provides health, JWT authentication, Prometheus metrics/monitoring
(Phase 2) and centralised logs in OpenSearch with correlation-ID search
and cross-service timelines (Phase 3). Every request carries a
correlation ID. When Prometheus/OpenSearch are unreachable the APIs say
so honestly; nothing fabricates data.
"""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .database import Base, engine, get_db
from .logs import (
    CorrelationMiddleware,
    OpenSearchClient,
    OpenSearchError,
    build_search_body,
    default_client,
    demo_scenario_entries,
    entry_to_document,
    new_correlation_id,
    summarise_timeline,
)
from .metrics import PrometheusMetricsMiddleware, metrics_response
from .models import User
from .monitoring import PrometheusClient, build_summary
from .schemas import (
    CorrelationTimelineOut,
    DemoScenarioOut,
    LogBatchIn,
    LogEntryIn,
    LogIngestOut,
    LogLevel,
    LogSearchOut,
    LoginRequest,
    ModuleStatus,
    MonitoringSummaryOut,
    OverviewOut,
    RegisterRequest,
    TokenOut,
    UserOut,
)
from .security import create_access_token, decode_access_token, hash_password, verify_password

# Core modules from the OpsPilot plan, with the roadmap phase that delivers each.
MODULES: list[ModuleStatus] = [
    ModuleStatus(name="Infrastructure monitoring", function="CPU, RAM, disk and network", phase=2, status="in_progress"),
    ModuleStatus(name="Docker monitoring", function="Container health and resource usage", phase=2, status="in_progress"),
    ModuleStatus(name="Kubernetes monitoring", function="Pod, deployment and node health", phase=5, status="planned"),
    ModuleStatus(name="Database monitoring", function="Connections, queries and availability", phase=2, status="planned"),
    ModuleStatus(name="Log intelligence", function="Centralised logs and correlation IDs", phase=3, status="in_progress"),
    ModuleStatus(name="Incident management", function="Alerts, ownership and resolution", phase=4, status="planned"),
    ModuleStatus(name="AI-powered RCA", function="Evidence-based root-cause suggestions", phase=5, status="planned"),
    ModuleStatus(name="Notification engine", function="Email and other alert channels", phase=4, status="planned"),
]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # MVP slice: create tables on startup. Alembic migrations are the
    # next step once the schema starts evolving (see README).
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="OpsPilot API", version="0.3.0", lifespan=lifespan)
app.add_middleware(PrometheusMetricsMiddleware)
app.add_middleware(CorrelationMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Correlation-ID"],
)


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization header",
        )
    email = decode_access_token(authorization.split(" ", 1)[1].strip())
    if email is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found"
        )
    return user


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "service": "opspilot-backend"}


@app.get("/metrics", include_in_schema=False)
def metrics():
    # Prometheus exposition format. Unauthenticated by design so Prometheus
    # can scrape it — keep the backend port on a trusted network only.
    return metrics_response()


@app.post("/api/auth/register", response_model=TokenOut, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, db: Session = Depends(get_db)) -> TokenOut:
    email = payload.email.lower()
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )
    user = User(
        email=email,
        full_name=payload.full_name.strip(),
        hashed_password=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return TokenOut(access_token=create_access_token(user.email), user=UserOut.model_validate(user))


@app.post("/api/auth/login", response_model=TokenOut)
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> TokenOut:
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Account is inactive"
        )
    return TokenOut(access_token=create_access_token(user.email), user=UserOut.model_validate(user))


@app.get("/api/auth/me", response_model=UserOut)
def me(current_user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(current_user)


def monitoring_summary() -> MonitoringSummaryOut:
    return build_summary(PrometheusClient(base_url=settings.prometheus_url))


@app.get("/api/monitoring/summary", response_model=MonitoringSummaryOut)
def get_monitoring_summary(
    _current_user: User = Depends(get_current_user),
) -> MonitoringSummaryOut:
    # Always 200: when Prometheus is unreachable the payload reports
    # available=false with a reason instead of failing or faking numbers.
    return monitoring_summary()


@app.get("/api/overview", response_model=OverviewOut)
def overview(_current_user: User = Depends(get_current_user)) -> OverviewOut:
    summary = monitoring_summary()
    services = (
        sum(1 for target in summary.targets if target.health == "up")
        if summary.available
        else 0
    )
    return OverviewOut(
        services=services,
        incidents=0,  # Incident management arrives in Phase 4.
        alerts=len(summary.alerts),
        phase="Phase 3 – Log intelligence",
        modules=MODULES,
    )


# --- Phase 3 log intelligence ----------------------------------------------


def get_opensearch_client() -> OpenSearchClient:
    return default_client()


@app.post(
    "/api/logs/ingest",
    response_model=LogIngestOut,
    status_code=status.HTTP_201_CREATED,
)
def ingest_logs(
    payload: LogBatchIn | LogEntryIn,
    _current_user: User = Depends(get_current_user),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> LogIngestOut:
    """Ingest one log entry or a batch ({"entries": [...]}) from any service."""
    entries = payload.entries if isinstance(payload, LogBatchIn) else [payload]
    documents = [entry_to_document(entry) for entry in entries]
    try:
        indexed = client.index_entries(documents)
    except OpenSearchError as exc:
        # Honest failure: nothing was stored, say so with 503.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    correlation_ids = sorted(
        {doc["correlation_id"] for doc in documents if doc.get("correlation_id")}
    )
    return LogIngestOut(indexed=indexed, correlation_ids=correlation_ids)


@app.get("/api/logs/search", response_model=LogSearchOut)
def search_logs(
    q: str | None = Query(default=None, max_length=500),
    service: str | None = Query(default=None, max_length=128),
    level: LogLevel | None = None,
    correlation_id: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    _current_user: User = Depends(get_current_user),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> LogSearchOut:
    # Always 200: unavailable OpenSearch is reported, never faked.
    body = build_search_body(
        q=q,
        service=service,
        level=level.value if level else None,
        correlation_id=correlation_id,
        limit=limit,
    )
    try:
        entries = client.search(body)
    except OpenSearchError as exc:
        return LogSearchOut(
            available=False, reason=str(exc),
            opensearch_url=client.base_url, entries=[],
        )
    return LogSearchOut(
        available=True, reason=None, opensearch_url=client.base_url, entries=entries
    )


@app.get(
    "/api/logs/correlation/{correlation_id}",
    response_model=CorrelationTimelineOut,
)
def correlation_timeline(
    correlation_id: str,
    _current_user: User = Depends(get_current_user),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> CorrelationTimelineOut:
    """Cross-service timeline for one correlation ID, oldest first."""
    body = build_search_body(correlation_id=correlation_id, limit=200, ascending=True)
    try:
        found = client.search(body)
    except OpenSearchError as exc:
        entries, summary = summarise_timeline(correlation_id, [])
        return CorrelationTimelineOut(
            available=False, reason=str(exc), opensearch_url=client.base_url,
            correlation_id=correlation_id, entries=entries, summary=summary,
        )
    entries, summary = summarise_timeline(correlation_id, found)
    return CorrelationTimelineOut(
        available=True, reason=None, opensearch_url=client.base_url,
        correlation_id=correlation_id, entries=entries, summary=summary,
    )


@app.post(
    "/api/logs/demo-scenario",
    response_model=DemoScenarioOut,
    status_code=status.HTTP_201_CREATED,
)
def demo_scenario(
    _current_user: User = Depends(get_current_user),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> DemoScenarioOut:
    """Seed the clearly-labelled payment API 504 demo across services.

    Demo data for walkthroughs/interviews: every entry carries
    metadata.demo=true. Returns the correlation ID to open as a timeline.
    """
    correlation_id = new_correlation_id()
    documents = [
        entry_to_document(entry) for entry in demo_scenario_entries(correlation_id)
    ]
    try:
        indexed = client.index_entries(documents)
    except OpenSearchError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return DemoScenarioOut(
        scenario="payment_504",
        correlation_id=correlation_id,
        entries_indexed=indexed,
        message=(
            "Demo scenario ingested (metadata.demo=true). Open "
            f"/api/logs/correlation/{correlation_id} for the timeline."
        ),
    )
