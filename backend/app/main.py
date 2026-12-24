"""OpsPilot API — Phase 5 (AI RCA + DevOps) slice.

Provides health, JWT authentication, Prometheus metrics/monitoring
(Phase 2), centralised logs in OpenSearch with correlation-ID search
and cross-service timelines (Phase 3), and incidents with lifecycle
timelines, service dependency mapping and resolution tracking
(Phase 4), and evidence-backed root-cause analysis with optional
local Ollama enhancement (Phase 5). Every request carries a
correlation ID. When Prometheus/OpenSearch/Ollama are unreachable the
APIs say so honestly; nothing fabricates data or AI output.
"""

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .database import Base, engine, get_db
from .incidents import (
    ALERT_SEVERITY_MAP,
    DEMO_DEPENDENCIES,
    add_event,
    apply_update,
    create_incident,
    ensure_dependency,
    incident_stats,
    service_graph,
)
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
from .models import Incident, RcaReport, ServiceDependency, User
from .monitoring import PrometheusClient, build_summary
from .rca import OllamaClient, build_rca, enhance_with_ollama, report_to_json
from .schemas import (
    CorrelationTimelineOut,
    DemoScenarioOut,
    DependencyCreateIn,
    DependencyOut,
    IncidentCreateIn,
    IncidentDemoOut,
    IncidentDetailOut,
    IncidentEventOut,
    IncidentFromAlertIn,
    IncidentFromCorrelationIn,
    IncidentNoteIn,
    IncidentOut,
    IncidentSeverity,
    IncidentStatsOut,
    IncidentStatus,
    IncidentUpdateIn,
    LogBatchIn,
    LogEntryIn,
    LogIngestOut,
    LogLevel,
    LogSearchOut,
    LoginRequest,
    ModuleStatus,
    MonitoringSummaryOut,
    OverviewOut,
    RcaFromCorrelationIn,
    RcaLlmStatus,
    RcaReportOut,
    RcaRequestIn,
    RegisterRequest,
    ServiceGraphOut,
    TokenOut,
    UserOut,
)
from .security import create_access_token, decode_access_token, hash_password, verify_password

# Core modules from the OpsPilot plan, with the roadmap phase that delivers each.
MODULES: list[ModuleStatus] = [
    ModuleStatus(name="Infrastructure monitoring", function="CPU, RAM, disk and network", phase=2, status="in_progress"),
    ModuleStatus(name="Docker monitoring", function="Container health and resource usage", phase=2, status="in_progress"),
    ModuleStatus(name="Kubernetes monitoring", function="Pod, deployment and node health", phase=5, status="in_progress"),
    ModuleStatus(name="Database monitoring", function="Connections, queries and availability", phase=2, status="in_progress"),
    ModuleStatus(name="Log intelligence", function="Centralised logs and correlation IDs", phase=3, status="in_progress"),
    ModuleStatus(name="Incident management", function="Alerts, ownership and resolution", phase=4, status="in_progress"),
    ModuleStatus(name="AI-powered RCA", function="Evidence-based root-cause suggestions", phase=5, status="in_progress"),
    ModuleStatus(name="Notification engine", function="Email and other alert channels", phase=4, status="in_progress"),
]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # MVP slice: create tables on startup. Alembic migrations are the
    # next step once the schema starts evolving (see README).
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="OpsPilot API", version="0.5.0", lifespan=lifespan)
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
def overview(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OverviewOut:
    summary = monitoring_summary()
    services = (
        sum(1 for target in summary.targets if target.health == "up")
        if summary.available
        else 0
    )
    open_incidents = db.scalar(
        select(func.count())
        .select_from(Incident)
        .where(Incident.status != IncidentStatus.resolved.value)
    ) or 0
    return OverviewOut(
        services=services,
        incidents=open_incidents,
        alerts=len(summary.alerts),
        phase="Phase 5 – AI RCA and DevOps",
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


# --- Phase 4 incident management -------------------------------------------
# NOTE: /api/incidents/stats, /from-correlation, /from-alert and /demo are
# declared before /api/incidents/{incident_id} so the literal paths win.


def _incident_or_404(db: Session, incident_id: int) -> Incident:
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Incident {incident_id} not found",
        )
    return incident


def _incident_detail(
    db: Session, incident: Incident, client: OpenSearchClient
) -> IncidentDetailOut:
    detail = IncidentDetailOut.model_validate(incident)
    detail.timeline = [
        IncidentEventOut.model_validate(event) for event in incident.events
    ]
    if incident.correlation_id:
        body = build_search_body(
            correlation_id=incident.correlation_id, limit=200, ascending=True
        )
        try:
            found = client.search(body)
        except OpenSearchError:
            found = []
            detail.correlation_available = False
        else:
            detail.correlation_available = True
            if found:
                _, summary = summarise_timeline(incident.correlation_id, found)
                detail.correlation_summary = summary
    return detail


@app.post(
    "/api/incidents",
    response_model=IncidentDetailOut,
    status_code=status.HTTP_201_CREATED,
)
def create_incident_endpoint(
    payload: IncidentCreateIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> IncidentDetailOut:
    incident = create_incident(
        db,
        title=payload.title,
        description=payload.description,
        severity=payload.severity,
        source="manual",
        service=payload.service,
        correlation_id=payload.correlation_id,
        owner=payload.owner,
        created_by=current_user.email,
    )
    return _incident_detail(db, incident, client)


@app.get("/api/incidents", response_model=list[IncidentOut])
def list_incidents(
    status_filter: IncidentStatus | None = Query(default=None, alias="status"),
    severity: IncidentSeverity | None = None,
    service: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[IncidentOut]:
    query = select(Incident)
    if status_filter is not None:
        query = query.where(Incident.status == status_filter.value)
    if severity is not None:
        query = query.where(Incident.severity == severity.value)
    if service:
        query = query.where(Incident.service == service)
    incidents = db.scalars(
        query.order_by(Incident.created_at.desc(), Incident.id.desc()).limit(limit)
    ).all()
    return [IncidentOut.model_validate(i) for i in incidents]


@app.get("/api/incidents/stats", response_model=IncidentStatsOut)
def get_incident_stats(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> IncidentStatsOut:
    return incident_stats(db)


@app.post(
    "/api/incidents/from-correlation",
    response_model=IncidentDetailOut,
    status_code=status.HTTP_201_CREATED,
)
def incident_from_correlation(
    payload: IncidentFromCorrelationIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> IncidentDetailOut:
    """Build an incident from a Phase 3 cross-service correlation timeline."""
    body = build_search_body(
        correlation_id=payload.correlation_id, limit=200, ascending=True
    )
    try:
        found = client.search(body)
    except OpenSearchError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    if not found:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No log entries found for correlation ID {payload.correlation_id}",
        )
    entries, summary = summarise_timeline(payload.correlation_id, found)
    severity = (
        IncidentSeverity.critical
        if summary.error_count > 0
        else IncidentSeverity.high
        if summary.warning_count > 0
        else IncidentSeverity.medium
    )
    first_error = next(
        (e for e in entries if e.level.value in ("error", "critical")), None
    )
    service = first_error.service if first_error else summary.services[0]
    title = payload.title or (
        f"{service} errors in request {payload.correlation_id[:8]}…"
        if summary.error_count
        else f"Investigate request {payload.correlation_id[:8]}…"
    )
    description = (
        f"Created from correlation ID {payload.correlation_id}: "
        f"{summary.total_entries} log entries across "
        f"{' → '.join(summary.services)}; {summary.error_count} errors, "
        f"{summary.warning_count} warnings"
        + (
            f"; span {summary.duration_ms:.0f}ms."
            if summary.duration_ms is not None
            else "."
        )
        + (
            f" First error: [{first_error.service}] {first_error.message}"
            if first_error
            else ""
        )
    )
    incident = create_incident(
        db,
        title=title,
        description=description,
        severity=severity,
        source="correlation",
        service=service,
        correlation_id=payload.correlation_id,
        owner=None,
        created_by=current_user.email,
    )
    return _incident_detail(db, incident, client)


@app.post(
    "/api/incidents/from-alert",
    response_model=IncidentDetailOut,
    status_code=status.HTTP_201_CREATED,
)
def incident_from_alert(
    payload: IncidentFromAlertIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> IncidentDetailOut:
    """Create an incident from a Phase 2 threshold-alert payload."""
    severity = ALERT_SEVERITY_MAP.get(payload.severity.strip().lower())
    if severity is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"Unknown alert severity '{payload.severity}'; expected one of "
                f"{sorted(ALERT_SEVERITY_MAP)}"
            ),
        )
    incident = create_incident(
        db,
        title=f"Alert: {payload.name}",
        description=payload.message or f"Threshold alert {payload.name} fired.",
        severity=severity,
        source="alert",
        service=payload.service,
        correlation_id=None,
        owner=None,
        created_by=current_user.email,
    )
    return _incident_detail(db, incident, client)


@app.post(
    "/api/incidents/demo",
    response_model=IncidentDemoOut,
    status_code=status.HTTP_201_CREATED,
)
def incident_demo(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> IncidentDemoOut:
    """Interview demo: payment 504 incident + dependency chain.

    Seeds the demo dependency graph and, when OpenSearch is reachable,
    the labelled payment 504 log scenario linked by correlation ID.
    Without OpenSearch it still creates the incident and says so —
    demo data is never passed off as real telemetry.
    """
    seeded: list[str] = []
    for service, depends_on, kind in DEMO_DEPENDENCIES:
        _, created = ensure_dependency(db, service, depends_on, kind)
        if created:
            seeded.append(f"{service} -> {depends_on} ({kind})")
    db.commit()

    correlation_id: str | None = new_correlation_id()
    logs_seeded = False
    log_note = ""
    try:
        documents = [
            entry_to_document(entry)
            for entry in demo_scenario_entries(correlation_id)
        ]
        client.index_entries(documents)
        logs_seeded = True
    except OpenSearchError as exc:
        log_note = f" OpenSearch unavailable, so no demo logs were seeded ({exc})."
        correlation_id = None

    incident = create_incident(
        db,
        title="[Demo] payment-api returning HTTP 504",
        description=(
            "Demo incident (seeded by POST /api/incidents/demo): "
            "api-gateway → payment-api → order-service, database query "
            "timeout downstream, HTTP 504 to the caller."
            + (
                f" Linked correlation ID {correlation_id} has the "
                "cross-service log timeline (metadata.demo=true)."
                if logs_seeded
                else log_note
            )
        ),
        severity=IncidentSeverity.critical,
        source="demo",
        service="payment-api",
        correlation_id=correlation_id,
        owner=None,
        created_by=current_user.email,
    )
    return IncidentDemoOut(
        incident=_incident_detail(db, incident, client),
        correlation_id=correlation_id,
        logs_seeded=logs_seeded,
        dependencies_seeded=seeded,
        message=(
            "Demo incident created. "
            + (
                f"Seeded {len(seeded)} dependency edges. "
                if seeded
                else "Demo dependency edges already existed. "
            )
            + (
                "Demo logs seeded under the correlation ID."
                if logs_seeded
                else "No demo logs seeded — OpenSearch unavailable."
            )
        ),
    )


@app.get("/api/incidents/{incident_id}", response_model=IncidentDetailOut)
def get_incident(
    incident_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> IncidentDetailOut:
    return _incident_detail(db, _incident_or_404(db, incident_id), client)


@app.patch("/api/incidents/{incident_id}", response_model=IncidentDetailOut)
def update_incident(
    incident_id: int,
    payload: IncidentUpdateIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> IncidentDetailOut:
    incident = _incident_or_404(db, incident_id)
    fields = payload.model_fields_set
    incident = apply_update(
        db,
        incident,
        actor=current_user.email,
        status=payload.status if "status" in fields else None,
        severity=payload.severity if "severity" in fields else None,
        owner=payload.owner,
        owner_sent="owner" in fields,
        resolution=payload.resolution if "resolution" in fields else None,
        title=payload.title if "title" in fields else None,
        description=payload.description if "description" in fields else None,
    )
    return _incident_detail(db, incident, client)


@app.post(
    "/api/incidents/{incident_id}/notes", response_model=IncidentDetailOut
)
def add_incident_note(
    incident_id: int,
    payload: IncidentNoteIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    client: OpenSearchClient = Depends(get_opensearch_client),
) -> IncidentDetailOut:
    incident = _incident_or_404(db, incident_id)
    add_event(db, incident, "note", payload.message.strip(), current_user.email)
    db.commit()
    db.refresh(incident)
    return _incident_detail(db, incident, client)


# --- Service dependency mapping --------------------------------------------


@app.post(
    "/api/services/dependencies",
    response_model=DependencyOut,
    status_code=status.HTTP_201_CREATED,
)
def create_dependency(
    payload: DependencyCreateIn,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DependencyOut:
    service = payload.service.strip()
    depends_on = payload.depends_on.strip()
    if service == depends_on:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A service cannot depend on itself",
        )
    dependency, created = ensure_dependency(
        db, service, depends_on, payload.kind.value
    )
    if not created:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Dependency {service} -> {depends_on} already exists",
        )
    db.commit()
    db.refresh(dependency)
    return DependencyOut.model_validate(dependency)


@app.get("/api/services/graph", response_model=ServiceGraphOut)
def get_service_graph(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ServiceGraphOut:
    nodes, edges = service_graph(db)
    return ServiceGraphOut(
        nodes=nodes,
        edges=[DependencyOut.model_validate(edge) for edge in edges],
    )


@app.delete(
    "/api/services/dependencies/{dependency_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_dependency(
    dependency_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    dependency = db.get(ServiceDependency, dependency_id)
    if dependency is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Dependency {dependency_id} not found",
        )
    db.delete(dependency)
    db.commit()


# --- Phase 5 AI RCA ---------------------------------------------------------
# Evidence assembly + deterministic heuristic ranking always run; Ollama
# is an optional, clearly-labelled narrative enhancement. Reports are
# persisted so the exact evidence shown at generation time can be re-read.


def get_ollama_client() -> OllamaClient:
    return OllamaClient(
        base_url=settings.ollama_url,
        model=settings.ollama_model,
        timeout=settings.ollama_timeout_seconds,
    )


def _run_rca(
    db: Session,
    *,
    incident: Incident | None,
    title: str,
    service: str,
    correlation_id: str | None,
    use_llm: bool | None,
    created_by: str,
    client: OpenSearchClient,
    ollama: OllamaClient,
) -> RcaReportOut:
    entries = []
    logs_available = False
    logs_reason: str | None = None
    if correlation_id:
        body = build_search_body(
            correlation_id=correlation_id, limit=200, ascending=True
        )
        try:
            entries = client.search(body)
            logs_available = True
        except OpenSearchError as exc:
            logs_reason = str(exc)

    nodes, edges = service_graph(db)
    del nodes  # graph nodes are derivable; RCA needs the edges
    incident_events = (
        [(event.event_type, event.message) for event in incident.events]
        if incident is not None
        else []
    )
    report = build_rca(
        incident_id=incident.id if incident is not None else None,
        incident_title=title,
        incident_service=service,
        correlation_id=correlation_id,
        entries=entries,
        logs_available=logs_available,
        logs_reason=logs_reason,
        incident_events=incident_events,
        dependency_edges=[(e.service, e.depends_on, e.kind) for e in edges],
        monitoring=monitoring_summary(),
    )

    want_llm = settings.ollama_enabled if use_llm is None else use_llm
    if want_llm:
        report = enhance_with_ollama(
            report, incident_title=title, client=ollama
        )
    else:
        report.llm = RcaLlmStatus(
            enabled=settings.ollama_enabled,
            used=False,
            model=settings.ollama_model if settings.ollama_enabled else None,
            status="disabled" if not settings.ollama_enabled else "not_requested",
        )

    stored = RcaReport(
        incident_id=incident.id if incident is not None else None,
        correlation_id=correlation_id,
        method=report.method,
        most_likely_cause=report.most_likely_cause,
        report_json=report_to_json(report),
        created_by=created_by,
    )
    db.add(stored)
    db.commit()
    db.refresh(stored)
    report.id = stored.id
    if incident is not None:
        add_event(
            db,
            incident,
            "note",
            f"RCA generated ({report.method}): {report.most_likely_cause}",
            created_by,
        )
        db.commit()
    return report


@app.post(
    "/api/incidents/{incident_id}/rca",
    response_model=RcaReportOut,
    status_code=status.HTTP_201_CREATED,
)
def generate_incident_rca(
    incident_id: int,
    payload: RcaRequestIn | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    client: OpenSearchClient = Depends(get_opensearch_client),
    ollama: OllamaClient = Depends(get_ollama_client),
) -> RcaReportOut:
    """Evidence-backed RCA for an incident (heuristic + optional Ollama)."""
    incident = _incident_or_404(db, incident_id)
    return _run_rca(
        db,
        incident=incident,
        title=incident.title,
        service=incident.service,
        correlation_id=incident.correlation_id,
        use_llm=payload.use_llm if payload else None,
        created_by=current_user.email,
        client=client,
        ollama=ollama,
    )


@app.get(
    "/api/incidents/{incident_id}/rca",
    response_model=list[RcaReportOut],
)
def list_incident_rca(
    incident_id: int,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RcaReportOut]:
    """Previously generated RCA reports for an incident, newest first."""
    _incident_or_404(db, incident_id)
    rows = db.scalars(
        select(RcaReport)
        .where(RcaReport.incident_id == incident_id)
        .order_by(RcaReport.created_at.desc(), RcaReport.id.desc())
        .limit(20)
    ).all()
    reports = []
    for row in rows:
        report = RcaReportOut.model_validate_json(row.report_json)
        report.id = row.id
        reports.append(report)
    return reports


@app.post(
    "/api/rca/from-correlation",
    response_model=RcaReportOut,
    status_code=status.HTTP_201_CREATED,
)
def rca_from_correlation(
    payload: RcaFromCorrelationIn,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    client: OpenSearchClient = Depends(get_opensearch_client),
    ollama: OllamaClient = Depends(get_ollama_client),
) -> RcaReportOut:
    """RCA directly from a correlation ID, without an incident.

    Honest failures: 503 when OpenSearch is unreachable, 404 when the
    correlation ID has no log entries — no evidence, no invented RCA.
    """
    body = build_search_body(
        correlation_id=payload.correlation_id, limit=200, ascending=True
    )
    try:
        entries = client.search(body)
    except OpenSearchError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    if not entries:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"No log entries found for correlation ID "
                f"{payload.correlation_id}"
            ),
        )
    # Reuse _run_rca's assembly by pre-seeding through a second search is
    # wasteful; instead build directly with the entries already fetched.
    _nodes, edges = service_graph(db)
    service = payload.service or entries[0].service
    title = payload.title or f"RCA for request {payload.correlation_id[:8]}…"
    report = build_rca(
        incident_id=None,
        incident_title=title,
        incident_service=service,
        correlation_id=payload.correlation_id,
        entries=entries,
        logs_available=True,
        logs_reason=None,
        incident_events=[],
        dependency_edges=[(e.service, e.depends_on, e.kind) for e in edges],
        monitoring=monitoring_summary(),
    )
    want_llm = settings.ollama_enabled if payload.use_llm is None else payload.use_llm
    if want_llm:
        report = enhance_with_ollama(report, incident_title=title, client=ollama)
    else:
        report.llm = RcaLlmStatus(
            enabled=settings.ollama_enabled,
            used=False,
            model=settings.ollama_model if settings.ollama_enabled else None,
            status="disabled" if not settings.ollama_enabled else "not_requested",
        )
    stored = RcaReport(
        incident_id=None,
        correlation_id=payload.correlation_id,
        method=report.method,
        most_likely_cause=report.most_likely_cause,
        report_json=report_to_json(report),
        created_by=current_user.email,
    )
    db.add(stored)
    db.commit()
    db.refresh(stored)
    report.id = stored.id
    return report
