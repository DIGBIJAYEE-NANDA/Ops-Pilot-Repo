"""Phase 3 log intelligence tests: correlation IDs, timeline, degradation."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.logs import (
    OpenSearchClient,
    build_search_body,
    demo_scenario_entries,
    sanitise_correlation_id,
    summarise_timeline,
)
from app.main import app, get_opensearch_client
from app.schemas import LogEntryOut, LogLevel

EMAIL = "logs@example.com"
PASSWORD = "correct-horse-battery"


def _token(client) -> str:
    client.post(
        "/api/auth/register",
        json={"email": EMAIL, "password": PASSWORD, "full_name": "Logs"},
    )
    login = client.post(
        "/api/auth/login", json={"email": EMAIL, "password": PASSWORD}
    )
    return login.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# --- Correlation middleware --------------------------------------------------


def test_correlation_id_echoed_when_provided(client):
    response = client.get(
        "/health", headers={"X-Correlation-ID": "req-abc-123"}
    )
    assert response.headers["x-correlation-id"] == "req-abc-123"


def test_correlation_id_generated_when_absent_or_unsafe(client):
    generated = client.get("/health").headers["x-correlation-id"]
    assert len(generated) == 36  # UUID
    unsafe = client.get(
        "/health", headers={"X-Correlation-ID": "bad id with spaces!"}
    ).headers["x-correlation-id"]
    assert unsafe != "bad id with spaces!"
    assert sanitise_correlation_id("ok-id_1.2") == "ok-id_1.2"


# --- Timeline aggregation (pure logic) ---------------------------------------


def _entry(service, level, offset_ms, cid="cid-1"):
    base = datetime(2026, 12, 23, tzinfo=timezone.utc)
    return LogEntryOut(
        timestamp=base + timedelta(milliseconds=offset_ms),
        service=service,
        level=level,
        message=f"{service} event",
        correlation_id=cid,
    )


def test_summarise_timeline_orders_and_counts():
    entries = [
        _entry("payment-api", LogLevel.error, 3000),
        _entry("api-gateway", LogLevel.info, 0),
        _entry("order-service", LogLevel.warning, 1000),
        _entry("payment-api", LogLevel.info, 500),
    ]
    ordered, summary = summarise_timeline("cid-1", entries)
    assert [e.service for e in ordered] == [
        "api-gateway",
        "payment-api",
        "order-service",
        "payment-api",
    ]
    assert summary.services == ["api-gateway", "payment-api", "order-service"]
    assert summary.total_entries == 4
    assert summary.error_count == 1
    assert summary.warning_count == 1
    assert summary.duration_ms == 3000.0
    assert summary.first_timestamp < summary.last_timestamp


def test_summarise_timeline_empty():
    ordered, summary = summarise_timeline("missing", [])
    assert ordered == []
    assert summary.total_entries == 0
    assert summary.services == []
    assert summary.duration_ms is None


def test_demo_scenario_shape():
    entries = demo_scenario_entries("demo-cid")
    assert len(entries) >= 5
    assert all(e.correlation_id == "demo-cid" for e in entries)
    assert all(e.metadata["demo"] is True for e in entries)
    services = {e.service for e in entries}
    assert {"api-gateway", "payment-api", "order-service"} <= services
    assert any(
        e.level == LogLevel.error and e.metadata.get("status_code") == 504
        for e in entries
    )
    timestamps = [e.timestamp for e in entries]
    assert timestamps == sorted(timestamps)


def test_metadata_types_normalised_for_opensearch_mapping():
    # Regression (CI run #7): request logs index duration_ms as a float,
    # so demo/ingested int durations must be coerced to float or
    # OpenSearch rejects them with a mapper type conflict.
    from app.logs import entry_to_document, normalise_metadata
    from app.schemas import LogEntryIn

    assert normalise_metadata({"duration_ms": 730})["duration_ms"] == 730.0
    assert isinstance(
        normalise_metadata({"duration_ms": 730})["duration_ms"], float
    )
    assert normalise_metadata({"status_code": 504.0})["status_code"] == 504
    assert normalise_metadata({"custom": 1}) == {"custom": 1}
    for entry in demo_scenario_entries("demo-cid"):
        document = entry_to_document(entry)
        duration = document["metadata"].get("duration_ms")
        assert duration is None or isinstance(duration, float)
    doc = entry_to_document(
        LogEntryIn(
            service="svc", level=LogLevel.info, message="m",
            metadata={"duration_ms": 5},
        )
    )
    assert doc["metadata"]["duration_ms"] == 5.0


def test_build_search_body_filters_and_bounds():
    body = build_search_body(
        q="timeout", service="payment-api", level="error",
        correlation_id="cid", limit=9999,
    )
    assert body["size"] == 200
    assert body["sort"] == [{"timestamp": {"order": "desc"}}]
    filters = body["query"]["bool"]["filter"]
    assert {"term": {"service": "payment-api"}} in filters
    assert {"term": {"correlation_id": "cid"}} in filters
    assert build_search_body()["query"] == {"match_all": {}}


# --- Endpoints without OpenSearch (conftest points at 127.0.0.1:9) ---------


def test_log_endpoints_require_auth(client):
    assert client.get("/api/logs/search").status_code == 401
    assert client.get("/api/logs/correlation/x").status_code == 401
    assert client.post("/api/logs/ingest", json={}).status_code == 401
    assert client.post("/api/logs/demo-scenario").status_code == 401


def test_search_graceful_unavailable(client):
    response = client.get("/api/logs/search", headers=_auth(_token(client)))
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["reason"]
    assert body["entries"] == []


def test_correlation_graceful_unavailable(client):
    response = client.get(
        "/api/logs/correlation/abc-123", headers=_auth(_token(client))
    )
    assert response.status_code == 200
    body = response.json()
    assert body["available"] is False
    assert body["entries"] == []
    assert body["summary"]["total_entries"] == 0


def test_ingest_honest_503_when_opensearch_down(client):
    response = client.post(
        "/api/logs/ingest",
        headers=_auth(_token(client)),
        json={"service": "payment-api", "level": "error", "message": "boom"},
    )
    assert response.status_code == 503
    assert "OpenSearch" in response.json()["detail"]


def test_demo_scenario_honest_503_when_opensearch_down(client):
    response = client.post(
        "/api/logs/demo-scenario", headers=_auth(_token(client))
    )
    assert response.status_code == 503


def test_ingest_validation_rejects_bad_level_and_empty(client):
    headers = _auth(_token(client))
    bad_level = client.post(
        "/api/logs/ingest",
        headers=headers,
        json={"service": "svc", "level": "shouty", "message": "hi"},
    )
    assert bad_level.status_code == 422
    empty_batch = client.post(
        "/api/logs/ingest", headers=headers, json={"entries": []}
    )
    assert empty_batch.status_code == 422


# --- Happy path against a fake OpenSearch ------------------------------------


class FakeOpenSearch:
    """In-memory stand-in implementing index create, _bulk and _search."""

    def __init__(self):
        self.documents: list[dict] = []
        self.indexes: set[str] = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "PUT":
            index = path.strip("/")
            if index in self.indexes:
                return httpx.Response(
                    400,
                    json={"error": {"type": "resource_already_exists_exception"}},
                )
            self.indexes.add(index)
            return httpx.Response(200, json={"acknowledged": True})
        if path == "/_bulk":
            lines = request.content.decode().strip().splitlines()
            items = []
            for i in range(0, len(lines), 2):
                self.documents.append(json.loads(lines[i + 1]))
                items.append({"index": {"status": 201}})
            return httpx.Response(200, json={"errors": False, "items": items})
        if path.endswith("/_search"):
            body = json.loads(request.content)
            docs = list(self.documents)
            bool_query = (body.get("query") or {}).get("bool") or {}
            for term_filter in bool_query.get("filter", []):
                field, value = next(iter(term_filter["term"].items()))
                docs = [d for d in docs if d.get(field) == value]
            for match in bool_query.get("must", []):
                text = match["match"]["message"].lower()
                docs = [d for d in docs if text in d["message"].lower()]
            reverse = body["sort"][0]["timestamp"]["order"] == "desc"
            docs.sort(key=lambda d: d["timestamp"], reverse=reverse)
            docs = docs[: body["size"]]
            return httpx.Response(
                200,
                json={
                    "hits": {
                        "total": {"value": len(docs)},
                        "hits": [{"_source": d} for d in docs],
                    }
                },
            )
        return httpx.Response(404, json={"error": "not found"})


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


def test_ingest_search_correlation_happy_path(client, fake_opensearch):
    headers = _auth(_token(client))
    ingest = client.post(
        "/api/logs/ingest",
        headers=headers,
        json={
            "entries": [
                {
                    "service": "payment-api",
                    "level": "error",
                    "message": "upstream timeout",
                    "correlation_id": "cid-happy",
                },
                {
                    "service": "api-gateway",
                    "level": "info",
                    "message": "request received",
                    "correlation_id": "cid-happy",
                },
            ]
        },
    )
    assert ingest.status_code == 201
    assert ingest.json() == {"indexed": 2, "correlation_ids": ["cid-happy"]}
    assert fake_opensearch.indexes  # daily index was created lazily

    search = client.get(
        "/api/logs/search",
        headers=headers,
        params={"service": "payment-api", "level": "error"},
    )
    assert search.status_code == 200
    body = search.json()
    assert body["available"] is True
    assert len(body["entries"]) == 1
    assert body["entries"][0]["message"] == "upstream timeout"

    timeline = client.get(
        "/api/logs/correlation/cid-happy", headers=headers
    ).json()
    assert timeline["available"] is True
    assert timeline["summary"]["total_entries"] == 2
    assert timeline["summary"]["error_count"] == 1
    assert set(timeline["summary"]["services"]) == {
        "payment-api",
        "api-gateway",
    }


def test_demo_scenario_against_fake_opensearch(client, fake_opensearch):
    headers = _auth(_token(client))
    demo = client.post("/api/logs/demo-scenario", headers=headers)
    assert demo.status_code == 201
    body = demo.json()
    assert body["scenario"] == "payment_504"
    assert body["entries_indexed"] >= 5
    assert all(d["metadata"]["demo"] is True for d in fake_opensearch.documents)

    timeline = client.get(
        f"/api/logs/correlation/{body['correlation_id']}", headers=headers
    ).json()
    assert timeline["summary"]["total_entries"] == body["entries_indexed"]
    assert timeline["summary"]["services"][0] == "api-gateway"
    assert timeline["summary"]["error_count"] >= 2
    assert timeline["entries"][-1]["metadata"]["status_code"] == 504
