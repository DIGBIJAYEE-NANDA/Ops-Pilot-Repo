from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=256)
    full_name: str = Field(default="", max_length=200)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class UserOut(BaseModel):
    id: int
    email: EmailStr
    full_name: str
    is_active: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class ModuleStatus(BaseModel):
    name: str
    function: str
    phase: int
    status: str  # "in_progress" | "planned"


class OverviewOut(BaseModel):
    services: int
    incidents: int
    alerts: int
    phase: str
    modules: list[ModuleStatus]


class HostMetrics(BaseModel):
    """Host usage percentages from node-exporter; None = no data yet."""

    cpu_percent: float | None = None
    memory_percent: float | None = None
    disk_percent: float | None = None


class TargetStatus(BaseModel):
    job: str
    instance: str
    health: str  # "up" | "down" | "unknown"
    last_error: str = ""


class ContainerMetric(BaseModel):
    name: str
    cpu_percent: float
    memory_mb: float


class MonitoringAlert(BaseModel):
    name: str
    severity: str  # "warning" | "critical"
    message: str
    value: float | None = None
    threshold: float | None = None


class MonitoringThresholds(BaseModel):
    cpu_percent: float
    memory_percent: float
    disk_percent: float


class DatabaseMetrics(BaseModel):
    """PostgreSQL metrics via postgres-exporter (Phase 5 closes the
    Phase 2 database-monitoring leftover). available=False / None values
    mean the exporter is not scraped or has no data yet — never faked."""

    available: bool = False
    up: bool | None = None
    active_connections: float | None = None
    max_connections: float | None = None
    database_size_bytes: float | None = None
    transactions_per_second: float | None = None
    cache_hit_ratio_percent: float | None = None


class MonitoringSummaryOut(BaseModel):
    available: bool
    reason: str | None = None
    prometheus_url: str
    checked_at: datetime
    host: HostMetrics
    targets: list[TargetStatus]
    containers: list[ContainerMetric]
    alerts: list[MonitoringAlert]
    thresholds: MonitoringThresholds
    database: DatabaseMetrics = Field(default_factory=DatabaseMetrics)


# --- Phase 3 log intelligence ---------------------------------------------


class LogLevel(str, Enum):
    debug = "debug"
    info = "info"
    warning = "warning"
    error = "error"
    critical = "critical"


class LogEntryIn(BaseModel):
    service: str = Field(min_length=1, max_length=128)
    level: LogLevel
    message: str = Field(min_length=1, max_length=4000)
    correlation_id: str | None = Field(default=None, max_length=128)
    timestamp: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class LogBatchIn(BaseModel):
    entries: list[LogEntryIn] = Field(min_length=1, max_length=100)


class LogEntryOut(BaseModel):
    timestamp: datetime
    service: str
    level: LogLevel
    message: str
    correlation_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class LogIngestOut(BaseModel):
    indexed: int
    correlation_ids: list[str]


class LogSearchOut(BaseModel):
    available: bool
    reason: str | None = None
    opensearch_url: str
    entries: list[LogEntryOut]


class CorrelationSummary(BaseModel):
    correlation_id: str
    total_entries: int
    services: list[str]  # in first-appearance order along the timeline
    error_count: int
    warning_count: int
    first_timestamp: datetime | None = None
    last_timestamp: datetime | None = None
    duration_ms: float | None = None


class CorrelationTimelineOut(BaseModel):
    available: bool
    reason: str | None = None
    opensearch_url: str
    correlation_id: str
    entries: list[LogEntryOut]
    summary: CorrelationSummary


class DemoScenarioOut(BaseModel):
    scenario: str
    correlation_id: str
    entries_indexed: int
    message: str


# --- Phase 4 incident management -------------------------------------------


class IncidentSeverity(str, Enum):
    critical = "critical"
    high = "high"
    medium = "medium"
    low = "low"


class IncidentStatus(str, Enum):
    open = "open"
    acknowledged = "acknowledged"
    resolved = "resolved"


class IncidentSource(str, Enum):
    manual = "manual"
    alert = "alert"
    correlation = "correlation"
    demo = "demo"


class DependencyKind(str, Enum):
    http = "http"
    database = "database"
    cache = "cache"
    queue = "queue"
    other = "other"


class IncidentCreateIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    description: str = Field(default="", max_length=4000)
    severity: IncidentSeverity = IncidentSeverity.medium
    service: str = Field(default="", max_length=128)
    correlation_id: str | None = Field(default=None, max_length=128)
    owner: str | None = Field(default=None, max_length=200)


class IncidentUpdateIn(BaseModel):
    """PATCH body; only fields actually sent are applied."""

    status: IncidentStatus | None = None
    severity: IncidentSeverity | None = None
    owner: str | None = Field(default=None, max_length=200)
    resolution: str | None = Field(default=None, max_length=4000)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    description: str | None = Field(default=None, max_length=4000)


class IncidentNoteIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class IncidentFromCorrelationIn(BaseModel):
    correlation_id: str = Field(min_length=1, max_length=128)
    title: str | None = Field(default=None, max_length=300)


class IncidentFromAlertIn(BaseModel):
    """A Phase 2 threshold-alert payload (name/severity/message from
    /api/monitoring/summary alerts, plus the affected service)."""

    name: str = Field(min_length=1, max_length=200)
    message: str = Field(default="", max_length=4000)
    # Monitoring alerts use warning|critical; incident severities are
    # critical|high|medium|low. Accept either vocabulary, map warning→high.
    severity: str = Field(default="high", max_length=16)
    service: str = Field(default="", max_length=128)


class IncidentEventOut(BaseModel):
    id: int
    event_type: str
    message: str
    actor: str
    created_at: datetime

    model_config = {"from_attributes": True}


class IncidentOut(BaseModel):
    id: int
    title: str
    description: str
    severity: IncidentSeverity
    status: IncidentStatus
    source: IncidentSource
    service: str
    correlation_id: str | None = None
    owner: str | None = None
    created_by: str
    created_at: datetime
    acknowledged_at: datetime | None = None
    resolved_at: datetime | None = None
    resolution: str | None = None

    model_config = {"from_attributes": True}


class IncidentDetailOut(IncidentOut):
    timeline: list[IncidentEventOut] = Field(default_factory=list)
    # Phase 3 correlation summary for the linked correlation ID, or None
    # when there is no correlation ID / OpenSearch is unavailable / no
    # entries exist. Never fabricated.
    correlation_summary: CorrelationSummary | None = None
    correlation_available: bool = False


class IncidentStatsOut(BaseModel):
    by_status: dict[str, int]
    by_severity: dict[str, int]
    open_critical: int
    resolved_count: int
    # Mean time to resolve in minutes over resolved incidents; None when
    # nothing has been resolved yet (no fake zero).
    mean_time_to_resolve_minutes: float | None = None


class DependencyCreateIn(BaseModel):
    service: str = Field(min_length=1, max_length=128)
    depends_on: str = Field(min_length=1, max_length=128)
    kind: DependencyKind = DependencyKind.http


class DependencyOut(BaseModel):
    id: int
    service: str
    depends_on: str
    kind: DependencyKind
    created_at: datetime

    model_config = {"from_attributes": True}


class ServiceGraphOut(BaseModel):
    nodes: list[str]
    edges: list[DependencyOut]


class IncidentDemoOut(BaseModel):
    incident: IncidentDetailOut
    correlation_id: str | None = None
    logs_seeded: bool
    dependencies_seeded: list[str]
    message: str


# --- Phase 5 AI RCA ---------------------------------------------------------


class RcaRequestIn(BaseModel):
    """use_llm=None means "follow OLLAMA_ENABLED"; True forces an attempt
    (still degrades honestly), False forces heuristic-only."""

    use_llm: bool | None = None


class RcaFromCorrelationIn(BaseModel):
    correlation_id: str = Field(min_length=1, max_length=128)
    title: str | None = Field(default=None, max_length=300)
    service: str = Field(default="", max_length=128)
    use_llm: bool | None = None


class RcaEvidenceItem(BaseModel):
    kind: str  # log_timeline|first_error|service_errors|warning|
    # dependency_graph|named_dependency|incident_event|monitoring|alert|database
    title: str
    detail: str
    service: str | None = None
    timestamp: datetime | None = None


class RcaCandidate(BaseModel):
    service: str
    score: float  # 0-100 heuristic score, not a probability
    confidence: str  # high | medium | low
    reasons: list[str] = Field(default_factory=list)
    suggested_checks: list[str] = Field(default_factory=list)


class RcaLlmStatus(BaseModel):
    """Honest labelling of the optional Ollama enhancement."""

    enabled: bool
    used: bool
    model: str | None = None
    # not_requested | disabled | ok | unavailable
    status: str
    # AI-generated text, present only when used=True. Never fabricated.
    narrative: str | None = None
    error: str | None = None


class RcaReportOut(BaseModel):
    id: int | None = None  # set when persisted
    incident_id: int | None = None
    correlation_id: str | None = None
    generated_at: datetime
    # heuristic | heuristic+ollama — the ranking is always heuristic;
    # Ollama only adds a labelled narrative.
    method: str
    summary: str
    most_likely_cause: str
    candidates: list[RcaCandidate] = Field(default_factory=list)
    evidence: list[RcaEvidenceItem] = Field(default_factory=list)
    logs_available: bool = False
    log_entries_considered: int = 0
    monitoring_available: bool = False
    llm: RcaLlmStatus
    limitations: list[str] = Field(default_factory=list)
