from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(200), default="")
    hashed_password: Mapped[str] = mapped_column(String(512))
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# --- Phase 4 incident management -------------------------------------------
# Plain string columns for severity/status/source/kind, validated at the
# API layer (Pydantic enums in schemas.py) so the schema stays portable
# between PostgreSQL and SQLite without native enum migrations.


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    # critical | high | medium | low
    severity: Mapped[str] = mapped_column(String(16), default="medium", index=True)
    # open | acknowledged | resolved
    status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    # manual | alert | correlation | demo
    source: Mapped[str] = mapped_column(String(16), default="manual")
    # Primary affected service.
    service: Mapped[str] = mapped_column(String(128), default="", index=True)
    correlation_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    owner: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_by: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)

    events: Mapped[list["IncidentEvent"]] = relationship(
        back_populates="incident",
        cascade="all, delete-orphan",
        order_by="IncidentEvent.created_at, IncidentEvent.id",
    )


class IncidentEvent(Base):
    """One entry on an incident's timeline; every lifecycle change adds one."""

    __tablename__ = "incident_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    # created | acknowledged | assigned | status_change | note | resolved
    # | notification
    event_type: Mapped[str] = mapped_column(String(24))
    message: Mapped[str] = mapped_column(Text, default="")
    actor: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow
    )

    incident: Mapped[Incident] = relationship(back_populates="events")


class ServiceDependency(Base):
    """`service` depends on `depends_on` (directed edge of the service graph)."""

    __tablename__ = "service_dependencies"
    __table_args__ = (
        UniqueConstraint("service", "depends_on", name="uq_service_dependency_pair"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    service: Mapped[str] = mapped_column(String(128), index=True)
    depends_on: Mapped[str] = mapped_column(String(128), index=True)
    # http | database | cache | queue | other
    kind: Mapped[str] = mapped_column(String(16), default="http")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow
    )


class RcaReport(Base):
    """A persisted Phase 5 RCA report (heuristic, optionally + Ollama).

    The full report is stored as JSON text so the exact evidence,
    ranking, limitations and AI-labelling shown at generation time can
    be re-read later — an RCA must not silently change after the fact.
    """

    __tablename__ = "rca_reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    incident_id: Mapped[int | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), nullable=True, index=True
    )
    correlation_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    # heuristic | heuristic+ollama
    method: Mapped[str] = mapped_column(String(32), default="heuristic")
    most_likely_cause: Mapped[str] = mapped_column(Text, default="")
    report_json: Mapped[str] = mapped_column(Text, default="{}")
    created_by: Mapped[str] = mapped_column(String(320), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow
    )
