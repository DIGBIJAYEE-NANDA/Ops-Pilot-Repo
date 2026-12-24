"""Phase 2 monitoring: query Prometheus and evaluate threshold alerts.

OpsPilot reads metrics from Prometheus (which scrapes the backend,
node-exporter and cAdvisor — see docker-compose.yml) and evaluates its own
threshold alerts on the values it finds. If Prometheus is unreachable the
summary reports an honest "unavailable" state; numbers are never invented.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

from .schemas import (
    ContainerMetric,
    DatabaseMetrics,
    HostMetrics,
    MonitoringAlert,
    MonitoringSummaryOut,
    MonitoringThresholds,
    TargetStatus,
)

# Thresholds (percent). The same values are mirrored as Prometheus alert
# rules in monitoring/prometheus/alerts.yml.
THRESHOLDS = MonitoringThresholds(
    cpu_percent=80.0, memory_percent=85.0, disk_percent=90.0
)

# PromQL queries. node-exporter provides host metrics, cAdvisor provides
# per-container metrics. rate(...[2m]) needs a couple of scrapes before it
# returns data, so values may be null for the first minute after startup.
HOST_CPU_QUERY = '100 - (avg(rate(node_cpu_seconds_total{mode="idle"}[2m])) * 100)'
HOST_MEMORY_QUERY = (
    "100 * (1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes))"
)
HOST_DISK_QUERY = (
    "max(100 * (1 - ("
    'node_filesystem_avail_bytes{mountpoint="/", fstype!=""} / '
    'node_filesystem_size_bytes{mountpoint="/", fstype!=""}'
    ")))"
)
CONTAINER_CPU_QUERY = (
    'sum by (name) (rate(container_cpu_usage_seconds_total{name!=""}[2m])) * 100'
)
CONTAINER_MEMORY_QUERY = (
    'sum by (name) (container_memory_working_set_bytes{name!=""})'
)

MAX_CONTAINERS = 8

# Phase 5: database monitoring via prometheuscommunity/postgres-exporter
# (closes the Phase 2 leftover). pg_up exists only when the exporter is
# scraped; absent series degrade to available=False, never fake numbers.
DB_UP_QUERY = "pg_up"
DB_CONNECTIONS_QUERY = 'sum(pg_stat_database_numbackends{datname!=""})'
DB_MAX_CONNECTIONS_QUERY = "pg_settings_max_connections"
DB_SIZE_QUERY = 'sum(pg_database_size_bytes{datname!=""})'
DB_TPS_QUERY = (
    "sum(rate(pg_stat_database_xact_commit[2m]))"
    " + sum(rate(pg_stat_database_xact_rollback[2m]))"
)
DB_CACHE_HIT_QUERY = (
    "100 * sum(pg_stat_database_blks_hit)"
    " / (sum(pg_stat_database_blks_hit) + sum(pg_stat_database_blks_read))"
)


class PrometheusError(Exception):
    """Prometheus could not be queried or returned an unexpected payload."""


@dataclass
class PrometheusClient:
    """Minimal client for the Prometheus HTTP API (instant queries + targets).

    A custom httpx transport can be injected in tests.
    """

    base_url: str
    timeout: float = 3.0
    transport: httpx.BaseTransport | None = None

    def _get_json(self, path: str, params: dict | None = None) -> dict:
        url = f"{self.base_url.rstrip('/')}{path}"
        try:
            # trust_env=False: Prometheus is an internal service and must
            # never be reached through HTTP(S)_PROXY environment settings.
            with httpx.Client(
                timeout=self.timeout, transport=self.transport, trust_env=False
            ) as client:
                response = client.get(url, params=params)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise PrometheusError(f"Could not reach Prometheus at {self.base_url}: {exc}") from exc
        except ValueError as exc:
            raise PrometheusError(f"Prometheus at {self.base_url} returned invalid JSON") from exc
        if not isinstance(payload, dict) or payload.get("status") != "success":
            error = payload.get("error") if isinstance(payload, dict) else None
            raise PrometheusError(
                f"Prometheus query failed: {error or 'unexpected response'}"
            )
        return payload.get("data") or {}

    def query(self, promql: str) -> list[dict]:
        """Run an instant query and return the result vector."""
        data = self._get_json("/api/v1/query", params={"query": promql})
        result = data.get("result")
        if not isinstance(result, list):
            raise PrometheusError("Prometheus query returned no result vector")
        return result

    def targets(self) -> list[TargetStatus]:
        data = self._get_json("/api/v1/targets")
        targets: list[TargetStatus] = []
        for target in data.get("activeTargets") or []:
            labels = target.get("labels") or {}
            targets.append(
                TargetStatus(
                    job=labels.get("job", "unknown"),
                    instance=labels.get("instance", "unknown"),
                    health=target.get("health", "unknown"),
                    last_error=target.get("lastError") or "",
                )
            )
        return targets


def first_value(result: list[dict]) -> float | None:
    """Extract the numeric value of the first series, or None if absent."""
    for series in result:
        value = series.get("value")
        if isinstance(value, (list, tuple)) and len(value) == 2:
            try:
                return float(value[1])
            except (TypeError, ValueError):
                return None
    return None


def parse_containers(
    cpu_result: list[dict], memory_result: list[dict]
) -> list[ContainerMetric]:
    """Merge cAdvisor CPU/memory series by container name, busiest first."""
    by_name: dict[str, dict[str, float | None]] = {}
    for series in cpu_result:
        name = (series.get("metric") or {}).get("name")
        if name:
            by_name.setdefault(name, {})["cpu"] = first_value([series])
    for series in memory_result:
        name = (series.get("metric") or {}).get("name")
        if name:
            by_name.setdefault(name, {})["memory"] = first_value([series])

    containers = [
        ContainerMetric(
            name=name,
            cpu_percent=round(values.get("cpu") or 0.0, 2),
            memory_mb=round((values.get("memory") or 0.0) / (1024 * 1024), 1),
        )
        for name, values in by_name.items()
    ]
    containers.sort(key=lambda c: (c.cpu_percent, c.memory_mb), reverse=True)
    return containers[:MAX_CONTAINERS]


def evaluate_alerts(
    host: HostMetrics,
    targets: list[TargetStatus],
    database: DatabaseMetrics | None = None,
) -> list[MonitoringAlert]:
    """Threshold alerts evaluated by OpsPilot itself on the latest values."""
    alerts: list[MonitoringAlert] = []
    checks = [
        ("HostHighCpu", "Host CPU", host.cpu_percent, THRESHOLDS.cpu_percent),
        (
            "HostHighMemory",
            "Host memory",
            host.memory_percent,
            THRESHOLDS.memory_percent,
        ),
        ("HostHighDisk", "Host disk", host.disk_percent, THRESHOLDS.disk_percent),
    ]
    for name, label, value, threshold in checks:
        if value is not None and value > threshold:
            alerts.append(
                MonitoringAlert(
                    name=name,
                    severity="warning",
                    message=f"{label} usage is {value:.1f}% (threshold {threshold:.0f}%)",
                    value=round(value, 2),
                    threshold=threshold,
                )
            )
    for target in targets:
        if target.health != "up":
            alerts.append(
                MonitoringAlert(
                    name="TargetDown",
                    severity="critical",
                    message=(
                        f"Scrape target {target.job} ({target.instance}) "
                        f"is {target.health}"
                    ),
                    value=None,
                    threshold=None,
                )
            )
    if database is not None and database.available:
        if database.up is False:
            alerts.append(
                MonitoringAlert(
                    name="DatabaseDown",
                    severity="critical",
                    message="PostgreSQL exporter reports the database is down (pg_up=0)",
                    value=0.0,
                    threshold=1.0,
                )
            )
        if (
            database.active_connections is not None
            and database.max_connections
            and database.active_connections > 0.8 * database.max_connections
        ):
            alerts.append(
                MonitoringAlert(
                    name="DatabaseHighConnections",
                    severity="warning",
                    message=(
                        f"PostgreSQL connections {database.active_connections:.0f}/"
                        f"{database.max_connections:.0f} (>80% of max)"
                    ),
                    value=round(database.active_connections, 2),
                    threshold=round(0.8 * database.max_connections, 2),
                )
            )
    return alerts


def build_database_metrics(client: PrometheusClient) -> DatabaseMetrics:
    """PostgreSQL metrics; all-None/unavailable when exporter is absent."""
    up_value = first_value(_safe_query(client, DB_UP_QUERY))
    if up_value is None:
        return DatabaseMetrics(available=False)
    return DatabaseMetrics(
        available=True,
        up=up_value >= 1,
        active_connections=_round_or_none(
            first_value(_safe_query(client, DB_CONNECTIONS_QUERY))
        ),
        max_connections=_round_or_none(
            first_value(_safe_query(client, DB_MAX_CONNECTIONS_QUERY))
        ),
        database_size_bytes=_round_or_none(
            first_value(_safe_query(client, DB_SIZE_QUERY))
        ),
        transactions_per_second=_round_or_none(
            first_value(_safe_query(client, DB_TPS_QUERY))
        ),
        cache_hit_ratio_percent=_round_or_none(
            first_value(_safe_query(client, DB_CACHE_HIT_QUERY))
        ),
    )


def _safe_query(client: PrometheusClient, promql: str) -> list[dict]:
    """A single failing metric query yields no data, not a failed summary."""
    try:
        return client.query(promql)
    except PrometheusError:
        return []


def _round_or_none(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None


def build_summary(client: PrometheusClient) -> MonitoringSummaryOut:
    """Build the monitoring summary; never raises for Prometheus problems."""
    checked_at = datetime.now(timezone.utc)
    try:
        targets = client.targets()
    except PrometheusError as exc:
        return MonitoringSummaryOut(
            available=False,
            reason=str(exc),
            prometheus_url=client.base_url,
            checked_at=checked_at,
            host=HostMetrics(),
            targets=[],
            containers=[],
            alerts=[],
            thresholds=THRESHOLDS,
        )

    host = HostMetrics(
        cpu_percent=_round_or_none(first_value(_safe_query(client, HOST_CPU_QUERY))),
        memory_percent=_round_or_none(
            first_value(_safe_query(client, HOST_MEMORY_QUERY))
        ),
        disk_percent=_round_or_none(first_value(_safe_query(client, HOST_DISK_QUERY))),
    )
    containers = parse_containers(
        _safe_query(client, CONTAINER_CPU_QUERY),
        _safe_query(client, CONTAINER_MEMORY_QUERY),
    )
    database = build_database_metrics(client)
    return MonitoringSummaryOut(
        available=True,
        reason=None,
        prometheus_url=client.base_url,
        checked_at=checked_at,
        host=host,
        targets=targets,
        containers=containers,
        alerts=evaluate_alerts(host, targets, database),
        thresholds=THRESHOLDS,
        database=database,
    )
