"""Phase 4 incident management: lifecycle, timeline, graph, notifications.

Incidents are real database rows (PostgreSQL in Compose, SQLite in tests).
Every lifecycle change appends an IncidentEvent, so the incident timeline
is an audit trail rather than a reconstructed guess.

Notification engine (minimal, honest): creating or resolving an incident
appends a ``notification`` timeline event. If NOTIFICATION_WEBHOOK_URL is
configured, a JSON payload is POSTed there best-effort (short timeout,
failures recorded on the event, never failing the request). There is no
email/SMTP sending yet — documented as future work in the README rather
than pretended.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .config import settings
from .models import Incident, IncidentEvent, ServiceDependency
from .schemas import (
    IncidentSeverity,
    IncidentStatsOut,
    IncidentStatus,
)

# Demo dependency chain for the payment 504 walkthrough. Seeded only by
# POST /api/incidents/demo and clearly labelled as demo data there.
DEMO_DEPENDENCIES: list[tuple[str, str, str]] = [
    ("api-gateway", "payment-api", "http"),
    ("payment-api", "order-service", "http"),
    ("order-service", "postgres", "database"),
    ("payment-api", "redis", "cache"),
]

# Phase 2 monitoring alerts use warning|critical; map onto incident
# severities. Unknown values are rejected by the caller.
ALERT_SEVERITY_MAP = {
    "critical": IncidentSeverity.critical,
    "warning": IncidentSeverity.high,
    "high": IncidentSeverity.high,
    "medium": IncidentSeverity.medium,
    "low": IncidentSeverity.low,
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _aware(value: datetime) -> datetime:
    """SQLite returns naive datetimes; treat stored values as UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def add_event(
    db: Session,
    incident: Incident,
    event_type: str,
    message: str,
    actor: str,
) -> IncidentEvent:
    event = IncidentEvent(
        incident_id=incident.id,
        event_type=event_type,
        message=message,
        actor=actor,
    )
    db.add(event)
    return event


def notify(db: Session, incident: Incident, action: str, actor: str) -> None:
    """Record a notification on the timeline; POST webhook if configured.

    Best-effort by design: a broken webhook must never fail the incident
    operation that triggered it, but the failure is recorded honestly.
    """
    webhook_url = settings.notification_webhook_url
    if not webhook_url:
        add_event(
            db,
            incident,
            "notification",
            f"Notification recorded for incident {action} "
            "(no NOTIFICATION_WEBHOOK_URL configured; timeline only).",
            actor,
        )
        return
    payload = {
        "event": f"incident.{action}",
        "incident_id": incident.id,
        "title": incident.title,
        "severity": incident.severity,
        "status": incident.status,
        "service": incident.service,
        "correlation_id": incident.correlation_id,
        "owner": incident.owner,
    }
    try:
        # trust_env=False: the webhook is an explicit operator choice;
        # never route it through ambient proxy environment variables.
        with httpx.Client(timeout=2.0, trust_env=False) as client:
            response = client.post(webhook_url, json=payload)
        if response.status_code >= 400:
            message = (
                f"Notification webhook for incident {action} returned "
                f"HTTP {response.status_code}."
            )
        else:
            message = (
                f"Notification webhook delivered for incident {action} "
                f"(HTTP {response.status_code})."
            )
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        message = f"Notification webhook for incident {action} failed: {exc}"
    add_event(db, incident, "notification", message, actor)


def create_incident(
    db: Session,
    *,
    title: str,
    description: str,
    severity: IncidentSeverity,
    source: str,
    service: str,
    correlation_id: str | None,
    owner: str | None,
    created_by: str,
) -> Incident:
    incident = Incident(
        title=title.strip(),
        description=description,
        severity=severity.value,
        status=IncidentStatus.open.value,
        source=source,
        service=service.strip(),
        correlation_id=correlation_id,
        owner=(owner.strip() if owner and owner.strip() else None),
        created_by=created_by,
    )
    db.add(incident)
    db.flush()  # assign incident.id for the timeline events
    add_event(
        db,
        incident,
        "created",
        f"Incident created (source: {source}, severity: {severity.value}"
        + (f", service: {incident.service}" if incident.service else "")
        + ").",
        created_by,
    )
    if incident.owner:
        add_event(
            db, incident, "assigned", f"Assigned to {incident.owner}.", created_by
        )
    notify(db, incident, "created", created_by)
    db.commit()
    db.refresh(incident)
    return incident


def apply_update(
    db: Session,
    incident: Incident,
    *,
    actor: str,
    status: IncidentStatus | None = None,
    severity: IncidentSeverity | None = None,
    owner: str | None = None,
    owner_sent: bool = False,
    resolution: str | None = None,
    title: str | None = None,
    description: str | None = None,
) -> Incident:
    """Apply a PATCH, appending a timeline event per actual change.

    Lifecycle rules:
    - acknowledged: sets acknowledged_at (first time only).
    - resolved: sets resolved_at and stores resolution text if given.
    - reopening (resolved -> open/acknowledged): clears resolved_at and
      resolution; acknowledged_at is kept as history.
    """
    now = utcnow()
    if title is not None and title.strip() and title.strip() != incident.title:
        add_event(
            db, incident, "status_change",
            f"Title changed from '{incident.title}' to '{title.strip()}'.", actor,
        )
        incident.title = title.strip()
    if description is not None and description != incident.description:
        incident.description = description
        add_event(db, incident, "status_change", "Description updated.", actor)
    if severity is not None and severity.value != incident.severity:
        add_event(
            db, incident, "status_change",
            f"Severity changed from {incident.severity} to {severity.value}.",
            actor,
        )
        incident.severity = severity.value
    if owner_sent:
        new_owner = owner.strip() if owner and owner.strip() else None
        if new_owner != incident.owner:
            incident.owner = new_owner
            add_event(
                db, incident, "assigned",
                f"Assigned to {new_owner}." if new_owner else "Owner unassigned.",
                actor,
            )
    if resolution is not None and status is None:
        incident.resolution = resolution
        add_event(db, incident, "note", "Resolution text updated.", actor)

    if status is not None and status.value != incident.status:
        previous = incident.status
        incident.status = status.value
        if status is IncidentStatus.acknowledged:
            if incident.acknowledged_at is None:
                incident.acknowledged_at = now
            if previous == IncidentStatus.resolved.value:
                incident.resolved_at = None
                incident.resolution = None
                add_event(
                    db, incident, "status_change",
                    "Incident reopened (acknowledged).", actor,
                )
            else:
                add_event(
                    db, incident, "acknowledged",
                    "Incident acknowledged.", actor,
                )
        elif status is IncidentStatus.resolved:
            incident.resolved_at = now
            if resolution is not None:
                incident.resolution = resolution
            add_event(
                db, incident, "resolved",
                "Incident resolved"
                + (f": {incident.resolution}" if incident.resolution else "."),
                actor,
            )
            notify(db, incident, "resolved", actor)
        elif status is IncidentStatus.open:
            if previous == IncidentStatus.resolved.value:
                incident.resolved_at = None
                incident.resolution = None
                add_event(
                    db, incident, "status_change", "Incident reopened.", actor
                )
            else:
                add_event(
                    db, incident, "status_change",
                    f"Status changed from {previous} to open.", actor,
                )
    elif status is not None and status is IncidentStatus.resolved:
        # Already resolved: allow updating the resolution text in place.
        if resolution is not None and resolution != incident.resolution:
            incident.resolution = resolution
            add_event(db, incident, "note", "Resolution text updated.", actor)

    db.commit()
    db.refresh(incident)
    return incident


def incident_stats(db: Session) -> IncidentStatsOut:
    by_status = {s.value: 0 for s in IncidentStatus}
    for status_value, count in db.execute(
        select(Incident.status, func.count()).group_by(Incident.status)
    ):
        by_status[status_value] = count
    by_severity = {s.value: 0 for s in IncidentSeverity}
    for severity_value, count in db.execute(
        select(Incident.severity, func.count()).group_by(Incident.severity)
    ):
        by_severity[severity_value] = count
    open_critical = db.scalar(
        select(func.count())
        .select_from(Incident)
        .where(
            Incident.severity == IncidentSeverity.critical.value,
            Incident.status != IncidentStatus.resolved.value,
        )
    ) or 0
    resolved = db.scalars(
        select(Incident).where(
            Incident.status == IncidentStatus.resolved.value,
            Incident.resolved_at.is_not(None),
        )
    ).all()
    mttr: float | None = None
    if resolved:
        total_minutes = sum(
            (_aware(i.resolved_at) - _aware(i.created_at)).total_seconds() / 60.0
            for i in resolved
            if i.resolved_at is not None
        )
        mttr = round(total_minutes / len(resolved), 2)
    return IncidentStatsOut(
        by_status=by_status,
        by_severity=by_severity,
        open_critical=open_critical,
        resolved_count=len(resolved),
        mean_time_to_resolve_minutes=mttr,
    )


def ensure_dependency(
    db: Session, service: str, depends_on: str, kind: str
) -> tuple[ServiceDependency, bool]:
    """Create the dependency if missing. Returns (row, created)."""
    existing = db.scalar(
        select(ServiceDependency).where(
            ServiceDependency.service == service,
            ServiceDependency.depends_on == depends_on,
        )
    )
    if existing is not None:
        return existing, False
    dependency = ServiceDependency(
        service=service, depends_on=depends_on, kind=kind
    )
    db.add(dependency)
    db.flush()
    return dependency, True


def service_graph(db: Session) -> tuple[list[str], list[ServiceDependency]]:
    edges = db.scalars(
        select(ServiceDependency).order_by(
            ServiceDependency.service, ServiceDependency.depends_on
        )
    ).all()
    nodes: set[str] = set()
    for edge in edges:
        nodes.add(edge.service)
        nodes.add(edge.depends_on)
    for (service,) in db.execute(
        select(Incident.service).where(Incident.service != "").distinct()
    ):
        nodes.add(service)
    return sorted(nodes), list(edges)
