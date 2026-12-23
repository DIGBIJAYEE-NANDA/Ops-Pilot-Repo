"""Phase 4 incident management tests: lifecycle, timeline, graph, demo."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

import app.incidents as incidents_module
from app.database import SessionLocal
from app.logs import OpenSearchClient
from app.main import app, get_opensearch_client
from app.models import Incident
from test_logs import FakeOpenSearch

EMAIL = "incidents@example.com"
PASSWORD = "correct-horse-battery"


def _token(client) -> str:
    client.post(
        "/api/auth/register",
        json={"email": EMAIL, "password": PASSWORD, "full_name": "Incidents"},
    )
    login = client.post(
        "/api/auth/login", json={"email": EMAIL, "password": PASSWORD}
    )
    return login.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create(client, headers, **overrides) -> dict:
    payload = {
        "title": "payment-api latency spike",
        "description": "p95 above 2s",
        "severity": "high",
        "service": "payment-api",
    }
    payload.update(overrides)
    response = client.post("/api/incidents", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture()
def fake_opensearch():
    fake = FakeOpenSearch()
    client = OpenSearchClient(
        base_url="http://opensearch:9200",
        transport=httpx.MockTransport(fake.handler),
    )
    app.dependency_overrides[get_opensearch_client] = lambda: client
    yield fake
    app.dependency_overrides.pop(get_opensearch_client, None)


# --- Auth + validation -------------------------------------------------------


def test_incident_endpoints_require_auth(client):
    assert client.get("/api/incidents").status_code == 401
    assert client.post("/api/incidents", json={}).status_code == 401
    assert client.get("/api/incidents/stats").status_code == 401
    assert client.get("/api/incidents/1").status_code == 401
    assert client.patch("/api/incidents/1", json={}).status_code == 401
    assert client.post("/api/incidents/1/notes", json={}).status_code == 401
    assert client.post("/api/incidents/from-correlation", json={}).status_code == 401
    assert client.post("/api/incidents/from-alert", json={}).status_code == 401
    assert client.post("/api/incidents/demo").status_code == 401
    assert client.get("/api/services/graph").status_code == 401
    assert client.post("/api/services/dependencies", json={}).status_code == 401
    assert client.delete("/api/services/dependencies/1").status_code == 401


def test_create_validation_errors(client):
    headers = _auth(_token(client))
    bad_severity = client.post(
        "/api/incidents",
        headers=headers,
        json={"title": "x", "severity": "shouty"},
    )
    assert bad_severity.status_code == 422
    empty_title = client.post(
        "/api/incidents", headers=headers, json={"title": ""}
    )
    assert empty_title.status_code == 422
    missing = client.get("/api/incidents/999999", headers=headers)
    assert missing.status_code == 404


# --- Create / list / filter ---------------------------------------------------


def test_create_incident_with_timeline_and_notification(client):
    headers = _auth(_token(client))
    body = _create(client, headers, owner="digbijayee")
    assert body["status"] == "open"
    assert body["source"] == "manual"
    assert body["severity"] == "high"
    assert body["owner"] == "digbijayee"
    assert body["created_by"] == EMAIL
    assert body["resolved_at"] is None
    event_types = [e["event_type"] for e in body["timeline"]]
    assert event_types == ["created", "assigned", "notification"]
    # No webhook configured in tests: timeline-only, said honestly.
    assert "no NOTIFICATION_WEBHOOK_URL" in body["timeline"][-1]["message"]
    assert body["correlation_summary"] is None


def test_list_and_filter_incidents(client):
    headers = _auth(_token(client))
    _create(client, headers, title="filter-me critical", severity="critical",
            service="filter-svc")
    _create(client, headers, title="filter-me low", severity="low",
            service="filter-svc")
    by_service = client.get(
        "/api/incidents", headers=headers, params={"service": "filter-svc"}
    ).json()
    assert len(by_service) == 2
    # Newest first.
    assert by_service[0]["title"] == "filter-me low"
    by_severity = client.get(
        "/api/incidents",
        headers=headers,
        params={"service": "filter-svc", "severity": "critical"},
    ).json()
    assert [i["title"] for i in by_severity] == ["filter-me critical"]
    by_status = client.get(
        "/api/incidents",
        headers=headers,
        params={"service": "filter-svc", "status": "resolved"},
    ).json()
    assert by_status == []


# --- Lifecycle ----------------------------------------------------------------


def test_lifecycle_ack_note_resolve_reopen(client):
    headers = _auth(_token(client))
    incident = _create(client, headers, title="lifecycle incident")
    iid = incident["id"]

    acked = client.patch(
        f"/api/incidents/{iid}", headers=headers,
        json={"status": "acknowledged"},
    ).json()
    assert acked["status"] == "acknowledged"
    assert acked["acknowledged_at"] is not None
    assert acked["timeline"][-1]["event_type"] == "acknowledged"

    noted = client.post(
        f"/api/incidents/{iid}/notes", headers=headers,
        json={"message": "Checking downstream postgres"},
    ).json()
    assert noted["timeline"][-1]["event_type"] == "note"
    assert "postgres" in noted["timeline"][-1]["message"]

    assigned = client.patch(
        f"/api/incidents/{iid}", headers=headers, json={"owner": "oncall"}
    ).json()
    assert assigned["owner"] == "oncall"
    assert assigned["timeline"][-1]["event_type"] == "assigned"

    resolved = client.patch(
        f"/api/incidents/{iid}", headers=headers,
        json={"status": "resolved", "resolution": "Restarted connection pool"},
    ).json()
    assert resolved["status"] == "resolved"
    assert resolved["resolved_at"] is not None
    assert resolved["resolution"] == "Restarted connection pool"
    types = [e["event_type"] for e in resolved["timeline"]]
    assert types[-2:] == ["resolved", "notification"]

    reopened = client.patch(
        f"/api/incidents/{iid}", headers=headers, json={"status": "open"}
    ).json()
    assert reopened["status"] == "open"
    assert reopened["resolved_at"] is None
    assert reopened["resolution"] is None
    assert reopened["acknowledged_at"] is not None  # history kept
    assert "reopened" in reopened["timeline"][-1]["message"]

    # Timeline is ascending and complete.
    stamps = [e["created_at"] for e in reopened["timeline"]]
    assert stamps == sorted(stamps)


def test_severity_change_appends_event(client):
    headers = _auth(_token(client))
    incident = _create(client, headers, title="severity incident",
                       severity="low")
    updated = client.patch(
        f"/api/incidents/{incident['id']}", headers=headers,
        json={"severity": "critical"},
    ).json()
    assert updated["severity"] == "critical"
    assert "Severity changed from low to critical" in (
        updated["timeline"][-1]["message"]
    )


def test_notification_webhook_failure_recorded_not_fatal(client, monkeypatch):
    monkeypatch.setattr(
        incidents_module,
        "settings",
        SimpleNamespace(notification_webhook_url="http://127.0.0.1:9/hook"),
    )
    headers = _auth(_token(client))
    body = _create(client, headers, title="webhook failure incident")
    notification = body["timeline"][-1]
    assert notification["event_type"] == "notification"
    assert "failed" in notification["message"]


# --- Stats / MTTR --------------------------------------------------------------


def test_stats_and_mttr_with_controlled_timestamps(client):
    headers = _auth(_token(client))
    first = _create(client, headers, title="mttr one", severity="critical",
                    service="mttr-svc")
    second = _create(client, headers, title="mttr two", severity="critical",
                     service="mttr-svc")
    for incident in (first, second):
        client.patch(
            f"/api/incidents/{incident['id']}", headers=headers,
            json={"status": "resolved", "resolution": "done"},
        )
    # Force known durations: 30 and 90 minutes.
    base = datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc)
    with SessionLocal() as db:
        for incident, minutes in ((first, 30), (second, 90)):
            row = db.get(Incident, incident["id"])
            row.created_at = base
            row.resolved_at = base + timedelta(minutes=minutes)
        db.commit()
        resolved_rows = db.scalars(
            select(Incident).where(Incident.status == "resolved")
        ).all()
        expected_mttr = round(
            sum(
                (
                    (r.resolved_at.replace(tzinfo=timezone.utc)
                     if r.resolved_at.tzinfo is None else r.resolved_at)
                    - (r.created_at.replace(tzinfo=timezone.utc)
                       if r.created_at.tzinfo is None else r.created_at)
                ).total_seconds() / 60.0
                for r in resolved_rows
            ) / len(resolved_rows),
            2,
        )

    stats = client.get("/api/incidents/stats", headers=headers).json()
    assert set(stats["by_status"]) == {"open", "acknowledged", "resolved"}
    assert set(stats["by_severity"]) == {"critical", "high", "medium", "low"}
    assert stats["by_status"]["resolved"] >= 2
    assert stats["resolved_count"] == len(resolved_rows)
    assert stats["mean_time_to_resolve_minutes"] == expected_mttr
    assert stats["open_critical"] >= 0


# --- Dependencies / graph -------------------------------------------------------


def test_dependency_crud_and_graph(client):
    headers = _auth(_token(client))
    created = client.post(
        "/api/services/dependencies", headers=headers,
        json={"service": "checkout-api", "depends_on": "payments-db",
              "kind": "database"},
    )
    assert created.status_code == 201, created.text
    dependency = created.json()
    assert dependency["kind"] == "database"

    duplicate = client.post(
        "/api/services/dependencies", headers=headers,
        json={"service": "checkout-api", "depends_on": "payments-db"},
    )
    assert duplicate.status_code == 409

    self_dep = client.post(
        "/api/services/dependencies", headers=headers,
        json={"service": "checkout-api", "depends_on": "checkout-api"},
    )
    assert self_dep.status_code == 422

    _create(client, headers, title="graph node incident",
            service="lonely-svc")
    graph = client.get("/api/services/graph", headers=headers).json()
    assert "checkout-api" in graph["nodes"]
    assert "payments-db" in graph["nodes"]
    # Services appearing only in incidents are nodes too.
    assert "lonely-svc" in graph["nodes"]
    assert any(
        e["service"] == "checkout-api" and e["depends_on"] == "payments-db"
        for e in graph["edges"]
    )

    deleted = client.delete(
        f"/api/services/dependencies/{dependency['id']}", headers=headers
    )
    assert deleted.status_code == 204
    graph = client.get("/api/services/graph", headers=headers).json()
    assert not any(e["id"] == dependency["id"] for e in graph["edges"])
    assert client.delete(
        f"/api/services/dependencies/{dependency['id']}", headers=headers
    ).status_code == 404


# --- From alert -----------------------------------------------------------------


def test_incident_from_alert(client):
    headers = _auth(_token(client))
    response = client.post(
        "/api/incidents/from-alert", headers=headers,
        json={
            "name": "HostHighCpu",
            "message": "Host CPU at 92% (threshold 80%)",
            "severity": "warning",
            "service": "host",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source"] == "alert"
    assert body["severity"] == "high"  # warning maps to high
    assert body["title"] == "Alert: HostHighCpu"
    assert "92%" in body["description"]

    bad = client.post(
        "/api/incidents/from-alert", headers=headers,
        json={"name": "X", "severity": "shouty"},
    )
    assert bad.status_code == 422


# --- From correlation -------------------------------------------------------------


def test_from_correlation_unavailable_503(client):
    headers = _auth(_token(client))
    response = client.post(
        "/api/incidents/from-correlation", headers=headers,
        json={"correlation_id": "whatever"},
    )
    assert response.status_code == 503


def test_from_correlation_no_entries_404(client, fake_opensearch):
    headers = _auth(_token(client))
    response = client.post(
        "/api/incidents/from-correlation", headers=headers,
        json={"correlation_id": "missing-cid"},
    )
    assert response.status_code == 404


def test_from_correlation_builds_incident(client, fake_opensearch):
    headers = _auth(_token(client))
    demo = client.post("/api/logs/demo-scenario", headers=headers).json()
    response = client.post(
        "/api/incidents/from-correlation", headers=headers,
        json={"correlation_id": demo["correlation_id"]},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source"] == "correlation"
    assert body["severity"] == "critical"  # demo timeline contains errors
    assert body["correlation_id"] == demo["correlation_id"]
    assert body["service"] == "order-service"  # first erroring service
    assert "api-gateway" in body["description"]
    assert "errors" in body["description"]
    # Detail embeds the linked correlation summary.
    assert body["correlation_available"] is True
    assert body["correlation_summary"]["total_entries"] == demo["entries_indexed"]
    assert body["correlation_summary"]["error_count"] >= 2


# --- Demo -------------------------------------------------------------------------


def test_demo_incident_without_opensearch_is_honest(client):
    headers = _auth(_token(client))
    response = client.post("/api/incidents/demo", headers=headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["logs_seeded"] is False
    assert body["correlation_id"] is None
    assert "OpenSearch unavailable" in body["message"]
    incident = body["incident"]
    assert incident["source"] == "demo"
    assert incident["severity"] == "critical"
    assert incident["service"] == "payment-api"
    assert "[Demo]" in incident["title"]
    # Dependency chain exists in the graph either way.
    graph = client.get("/api/services/graph", headers=headers).json()
    edges = {(e["service"], e["depends_on"]) for e in graph["edges"]}
    assert ("api-gateway", "payment-api") in edges
    assert ("payment-api", "order-service") in edges
    assert ("order-service", "postgres") in edges
    assert ("payment-api", "redis") in edges


def test_demo_incident_with_fake_opensearch(client, fake_opensearch):
    headers = _auth(_token(client))
    response = client.post("/api/incidents/demo", headers=headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["logs_seeded"] is True
    assert body["correlation_id"]
    assert body["incident"]["correlation_id"] == body["correlation_id"]
    assert body["incident"]["correlation_summary"]["error_count"] >= 2
    assert all(
        d["metadata"]["demo"] is True for d in fake_opensearch.documents
    )


def test_overview_counts_open_incidents(client):
    headers = _auth(_token(client))
    before = client.get("/api/overview", headers=headers).json()
    assert before["phase"] == "Phase 4 – Incident management"
    _create(client, headers, title="overview count incident")
    after = client.get("/api/overview", headers=headers).json()
    assert after["incidents"] == before["incidents"] + 1
