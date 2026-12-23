"""Phase 2 monitoring tests: thresholds, Prometheus parsing, degradation."""

import httpx

from app.monitoring import (
    PrometheusClient,
    build_summary,
    evaluate_alerts,
    first_value,
    parse_containers,
)
from app.schemas import HostMetrics, TargetStatus

EMAIL = "monitor@example.com"
PASSWORD = "correct-horse-battery"


def _token(client) -> str:
    client.post(
        "/api/auth/register",
        json={"email": EMAIL, "password": PASSWORD, "full_name": "Monitor"},
    )
    login = client.post(
        "/api/auth/login", json={"email": EMAIL, "password": PASSWORD}
    )
    return login.json()["access_token"]


# --- Threshold evaluation (pure logic) -------------------------------------


def test_alerts_fire_above_thresholds():
    host = HostMetrics(cpu_percent=91.5, memory_percent=40.0, disk_percent=95.0)
    alerts = evaluate_alerts(host, [])
    names = {a.name for a in alerts}
    assert names == {"HostHighCpu", "HostHighDisk"}
    cpu = next(a for a in alerts if a.name == "HostHighCpu")
    assert cpu.value == 91.5
    assert cpu.threshold == 80.0
    assert cpu.severity == "warning"


def test_no_alerts_at_or_below_thresholds_or_without_data():
    host = HostMetrics(cpu_percent=80.0, memory_percent=85.0, disk_percent=None)
    assert evaluate_alerts(host, []) == []


def test_target_down_alert_is_critical():
    targets = [
        TargetStatus(job="node-exporter", instance="node-exporter:9100", health="up"),
        TargetStatus(job="cadvisor", instance="cadvisor:8080", health="down"),
    ]
    alerts = evaluate_alerts(HostMetrics(), targets)
    assert len(alerts) == 1
    assert alerts[0].name == "TargetDown"
    assert alerts[0].severity == "critical"
    assert "cadvisor" in alerts[0].message


# --- Prometheus response parsing -------------------------------------------


def test_first_value_parses_and_handles_empty():
    assert first_value([{"metric": {}, "value": [1700000000, "42.5"]}]) == 42.5
    assert first_value([]) is None
    assert first_value([{"metric": {}}]) is None


def test_parse_containers_merges_and_sorts():
    cpu = [
        {"metric": {"name": "backend"}, "value": [0, "12.5"]},
        {"metric": {"name": "db"}, "value": [0, "3.0"]},
        {"metric": {"name": ""}, "value": [0, "99.0"]},
    ]
    memory = [
        {"metric": {"name": "backend"}, "value": [0, str(128 * 1024 * 1024)]},
        {"metric": {"name": "db"}, "value": [0, str(256 * 1024 * 1024)]},
    ]
    containers = parse_containers(cpu, memory)
    assert [c.name for c in containers] == ["backend", "db"]
    assert containers[0].cpu_percent == 12.5
    assert containers[0].memory_mb == 128.0
    assert containers[1].memory_mb == 256.0


def _prometheus_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/v1/targets":
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "activeTargets": [
                        {
                            "labels": {"job": "node-exporter", "instance": "node-exporter:9100"},
                            "health": "up",
                            "lastError": "",
                        },
                        {
                            "labels": {"job": "cadvisor", "instance": "cadvisor:8080"},
                            "health": "down",
                            "lastError": "connection refused",
                        },
                    ]
                },
            },
        )
    query = request.url.params.get("query", "")
    if "node_cpu_seconds_total" in query:
        value = "87.25"
    elif "MemAvailable" in query:
        value = "50.0"
    elif "node_filesystem" in query:
        value = "61.0"
    elif "container_cpu_usage_seconds_total" in query:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [
                        {"metric": {"name": "backend"}, "value": [0, "5.5"]}
                    ],
                },
            },
        )
    elif "container_memory_working_set_bytes" in query:
        return httpx.Response(
            200,
            json={
                "status": "success",
                "data": {
                    "resultType": "vector",
                    "result": [
                        {
                            "metric": {"name": "backend"},
                            "value": [0, str(64 * 1024 * 1024)],
                        }
                    ],
                },
            },
        )
    else:
        return httpx.Response(
            200,
            json={"status": "success", "data": {"resultType": "vector", "result": []}},
        )
    return httpx.Response(
        200,
        json={
            "status": "success",
            "data": {
                "resultType": "vector",
                "result": [{"metric": {}, "value": [0, value]}],
            },
        },
    )


def test_build_summary_with_mock_prometheus():
    client = PrometheusClient(
        base_url="http://prometheus:9090",
        transport=httpx.MockTransport(_prometheus_handler),
    )
    summary = build_summary(client)
    assert summary.available is True
    assert summary.host.cpu_percent == 87.25
    assert summary.host.memory_percent == 50.0
    assert summary.host.disk_percent == 61.0
    assert [t.job for t in summary.targets] == ["node-exporter", "cadvisor"]
    assert summary.containers[0].name == "backend"
    assert summary.containers[0].memory_mb == 64.0
    alert_names = {a.name for a in summary.alerts}
    assert alert_names == {"HostHighCpu", "TargetDown"}


def test_build_summary_unavailable_when_prometheus_down():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = PrometheusClient(
        base_url="http://prometheus:9090",
        transport=httpx.MockTransport(refuse),
    )
    summary = build_summary(client)
    assert summary.available is False
    assert "Could not reach Prometheus" in (summary.reason or "")
    assert summary.host.cpu_percent is None
    assert summary.targets == []
    assert summary.alerts == []


# --- HTTP endpoints ----------------------------------------------------------


def test_metrics_endpoint_exposes_prometheus_text(client):
    client.get("/health")
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    assert "opspilot_http_requests_total" in response.text
    assert 'route="/health"' in response.text
    assert "process_cpu_seconds_total" in response.text


def test_summary_requires_auth(client):
    assert client.get("/api/monitoring/summary").status_code == 401


def test_summary_graceful_unavailable_without_prometheus(client):
    token = _token(client)
    response = client.get(
        "/api/monitoring/summary", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["reason"]
    assert body["host"]["cpu_percent"] is None
    assert body["targets"] == []
    assert body["alerts"] == []
    assert body["thresholds"] == {
        "cpu_percent": 80.0,
        "memory_percent": 85.0,
        "disk_percent": 90.0,
    }


def test_overview_phase4_counts(client):
    token = _token(client)
    response = client.get(
        "/api/overview", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["phase"] == "Phase 4 – Incident management"
    # Prometheus is unreachable in tests: honest zeros, not sample data.
    assert body["services"] == 0
    assert body["alerts"] == 0
    statuses = {m["name"]: m["status"] for m in body["modules"]}
    assert statuses["Infrastructure monitoring"] == "in_progress"
    assert statuses["Docker monitoring"] == "in_progress"
    assert statuses["Log intelligence"] == "in_progress"
    assert statuses["Incident management"] == "in_progress"
    assert statuses["Notification engine"] == "in_progress"
