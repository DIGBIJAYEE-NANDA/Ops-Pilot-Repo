from datetime import datetime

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
