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
    cors_origins: tuple[str, ...] = tuple(
        origin.strip()
        for origin in os.getenv(
            "CORS_ORIGINS", "http://localhost:5173,http://localhost:8080"
        ).split(",")
        if origin.strip()
    )


settings = Settings()
