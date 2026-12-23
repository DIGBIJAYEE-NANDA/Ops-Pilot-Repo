"""Application configuration, read from environment variables.

Defaults are for local development only. In any shared or production
environment, set DATABASE_URL, JWT_SECRET and CORS_ORIGINS explicitly.
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # Default targets PostgreSQL (as provided by docker-compose.yml).
    # For local dev without Docker, set e.g. DATABASE_URL=sqlite:///./opspilot.db
    database_url: str = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://opspilot:opspilot_dev_password@db:5432/opspilot",
    )
    # DEV-ONLY default. Always override JWT_SECRET outside your own machine.
    jwt_secret: str = os.getenv("JWT_SECRET", "dev-only-change-me")
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = int(os.getenv("JWT_EXPIRE_MINUTES", "1440"))
    # Prometheus HTTP API base URL. Default matches the Compose service name;
    # for local dev without Docker, point it at a reachable Prometheus or
    # leave it — the monitoring summary reports "unavailable" gracefully.
    prometheus_url: str = os.getenv("PROMETHEUS_URL", "http://prometheus:9090")
    # OpenSearch HTTP API base URL (Phase 3 log intelligence). Default
    # matches the Compose service name; without Docker the log APIs report
    # "unavailable" / 503 honestly instead of pretending to store logs.
    opensearch_url: str = os.getenv("OPENSEARCH_URL", "http://opensearch:9200")
    # Best-effort shipping of the backend's own request logs to OpenSearch.
    # Never blocks or fails a request; disable in tests / low-RAM setups.
    log_shipping_enabled: bool = os.getenv(
        "LOG_SHIPPING_ENABLED", "true"
    ).strip().lower() in ("1", "true", "yes", "on")
    # Phase 4 notification engine (minimal): if set, incident created /
    # resolved events POST a JSON payload here, best-effort. Empty = the
    # notification is only recorded on the incident timeline. There is no
    # email/SMTP sending yet — that is future work, not faked here.
    notification_webhook_url: str = os.getenv("NOTIFICATION_WEBHOOK_URL", "").strip()
    cors_origins: tuple[str, ...] = tuple(
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS", "http://localhost:5173,http://localhost:8080"
        ).split(",")
        if origin.strip()
    )


settings = Settings()
