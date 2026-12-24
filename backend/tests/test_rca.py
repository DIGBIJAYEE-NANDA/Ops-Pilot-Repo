"""Phase 5 RCA tests: heuristic ranking, Ollama degradation/labelling,
persistence, and database-monitoring wiring."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.logs import OpenSearchClient, demo_scenario_entries, entry_to_document
from app.main import app, get_ollama_client, get_opensearch_client
from app.monitoring import PrometheusClient, build_database_metrics, evaluate_alerts
from app.rca import (
    OllamaClient,
    OllamaError,
    build_llm_prompt,
    build_rca,
    downstream_depths,
    enhance_with_ollama,
)
from app.schemas import DatabaseMetrics, HostMetrics, LogEntryOut, LogLevel
from test_logs import FakeOpenSearch

EMAIL = "rca@example.com"
PASSWORD = "rca-test-password"

DEMO_EDGES = [
    ("api-gateway", "payment-api", "http"),
    ("payment-api", "order-service", "http"),
    ("order-service", "postgres", "database"),
    ("payment-api", "redis", "cache"),
]


def _token(client) -> str:
    client.post(
        "/api/auth/register",
        json={"email": EMAIL, "password": PASSWORD, "full_name": "RCA"},
    )
    login = client.post(
        "/api/auth/login", json={"email": EMAIL, "password": PASSWORD}
    )
    return login.json()["access_token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _demo_entries() -> list[LogEntryOut]:
    return [
        LogEntryOut(
            timestamp=e.timestamp,
            service=e.service,
            level=e.level,
            message=e.message,
            correlation_id=e.correlation_id,
            metadata=e.metadata,
        )
        for e in demo_scenario_entries("corr-demo")
    ]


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


# --- Heuristic ranking (pure) ------------------------------------------------


def test_downstream_depths_bfs():
    depths = downstream_depths(
        [(s, d) for s, d, _ in DEMO_EDGES], ["api-gateway"]
    )
    assert depths == {
        "api-gateway": 0,
        "payment-api": 1,
        "order-service": 2,
        "postgres": 3,
        "redis": 2,
    }


def test_heuristic_ranks_order_service_and_postgres_above_gateway():
    report = build_rca(
        incident_id=1,
        incident_title="[Demo] payment-api returning HTTP 504",
        incident_service="payment-api",
        correlation_id="corr-demo",
        entries=_demo_entries(),
        logs_available=True,
        logs_reason=None,
        incident_events=[("created", "Incident created")],
        dependency_edges=DEMO_EDGES,
        monitoring=None,
    )
    assert report.method == "heuristic"
    assert report.llm.used is False
    services = [c.service for c in report.candidates]
    # First error was order-service (DB timeout); postgres is named in it.
    assert services[0] in ("order-service", "postgres")
    # The gateway only reported the 504 — symptom, ranked last-ish.
    assert services.index("api-gateway") > services.index("order-service")
    top = report.candidates[0]
    assert top.score > 30
    assert top.reasons
    assert any(e.kind == "first_error" for e in report.evidence)
    assert any(e.kind == "named_dependency" for e in report.evidence)
    assert "monitoring" in " ".join(report.limitations).lower()


def test_heuristic_without_logs_is_honest():
    report = build_rca(
        incident_id=2,
        incident_title="mystery outage",
        incident_service="payment-api",
        correlation_id=None,
        entries=[],
        logs_available=False,
        logs_reason="connection refused",
        incident_events=[],
        dependency_edges=[],
        monitoring=None,
    )
    assert report.log_entries_considered == 0
    assert any("unavailable" in item.lower() for item in report.limitations)
    assert any("correlation" in item.lower() for item in report.limitations)


def test_heuristic_no_evidence_no_invented_cause():
    report = build_rca(
        incident_id=None,
        incident_title="empty",
        incident_service="",
        correlation_id="corr-none",
        entries=[],
        logs_available=True,
        logs_reason=None,
        incident_events=[],
        dependency_edges=[],
        monitoring=None,
    )
    assert report.candidates == []
    assert "Insufficient evidence" in report.most_likely_cause


# --- Ollama client + enhancement ----------------------------------------------


def _ollama(handler) -> OllamaClient:
    return OllamaClient(
        base_url="http://ollama:11434",
        model="llama3.2:3b",
        transport=httpx.MockTransport(handler),
    )


def test_ollama_generate_ok():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/generate"
        return httpx.Response(200, json={"response": "Root cause: postgres."})

    assert _ollama(handler).generate("prompt") == "Root cause: postgres."


def test_ollama_generate_empty_and_down_raise():
    empty = _ollama(lambda r: httpx.Response(200, json={"response": "  "}))
    with pytest.raises(OllamaError, match="empty response"):
        empty.generate("prompt")

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(OllamaError, match="Could not reach Ollama"):
        _ollama(refuse).generate("prompt")


def test_enhance_with_ollama_labels_ai_output():
    report = build_rca(
        incident_id=1,
        incident_title="504s",
        incident_service="payment-api",
        correlation_id="corr-demo",
        entries=_demo_entries(),
        logs_available=True,
        logs_reason=None,
        incident_events=[],
        dependency_edges=DEMO_EDGES,
        monitoring=None,
    )
    fake = _ollama(
        lambda r: httpx.Response(200, json={"response": "AI narrative here."})
    )
    enhanced = enhance_with_ollama(report, incident_title="504s", client=fake)
    assert enhanced.method == "heuristic+ollama"
    assert enhanced.llm.used is True
    assert enhanced.llm.status == "ok"
    assert enhanced.llm.narrative == "AI narrative here."
    # Ranking remains the heuristic one.
    assert enhanced.candidates[0].service == report.candidates[0].service


def test_enhance_with_ollama_degrades_honestly():
    report = build_rca(
        incident_id=1,
        incident_title="504s",
        incident_service="payment-api",
        correlation_id="corr-demo",
        entries=_demo_entries(),
        logs_available=True,
        logs_reason=None,
        incident_events=[],
        dependency_edges=DEMO_EDGES,
        monitoring=None,
    )

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    degraded = enhance_with_ollama(
        report, incident_title="504s", client=_ollama(refuse)
    )
    assert degraded.method == "heuristic"
    assert degraded.llm.used is False
    assert degraded.llm.status == "unavailable"
    assert degraded.llm.narrative is None
    assert degraded.llm.error
    assert any("Ollama" in item for item in degraded.limitations)


def test_llm_prompt_contains_only_evidence_and_no_invent_instruction():
    report = build_rca(
        incident_id=1,
        incident_title="504s",
        incident_service="payment-api",
        correlation_id="corr-demo",
        entries=_demo_entries(),
        logs_available=True,
        logs_reason=None,
        incident_events=[],
        dependency_edges=DEMO_EDGES,
        monitoring=None,
    )
    prompt = build_llm_prompt(report, "504s")
    assert "Do not invent" in prompt
    assert "order-service" in prompt
    assert "corr-demo" in prompt


# --- API endpoints -------------------------------------------------------------


def test_rca_endpoints_require_auth(client):
    assert client.post("/api/incidents/1/rca", json={}).status_code == 401
    assert client.get("/api/incidents/1/rca").status_code == 401
    assert client.post("/api/rca/from-correlation", json={}).status_code == 401


def test_incident_rca_end_to_end_and_persisted(client, fake_opensearch):
    headers = _auth(_token(client))
    demo = client.post("/api/incidents/demo", headers=headers)
    assert demo.status_code == 201, demo.text
    incident_id = demo.json()["incident"]["id"]

    response = client.post(
        f"/api/incidents/{incident_id}/rca",
        headers=headers,
        json={"use_llm": False},
    )
    assert response.status_code == 201, response.text
    report = response.json()
    assert report["id"] is not None
    assert report["method"] == "heuristic"
    assert report["llm"]["used"] is False
    assert report["log_entries_considered"] == 7
    assert report["candidates"]
    assert report["candidates"][0]["service"] in ("order-service", "postgres")
    assert report["evidence"]

    listed = client.get(f"/api/incidents/{incident_id}/rca", headers=headers)
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == report["id"]
    assert listed.json()[0]["most_likely_cause"] == report["most_likely_cause"]

    # RCA generation is recorded on the incident timeline.
    detail = client.get(f"/api/incidents/{incident_id}", headers=headers).json()
    assert any("RCA generated" in e["message"] for e in detail["timeline"])


def test_incident_rca_with_fake_ollama(client, fake_opensearch):
    headers = _auth(_token(client))
    demo = client.post("/api/incidents/demo", headers=headers).json()
    incident_id = demo["incident"]["id"]

    fake_ollama = _ollama(
        lambda r: httpx.Response(200, json={"response": "Fake AI RCA."})
    )
    app.dependency_overrides[get_ollama_client] = lambda: fake_ollama
    try:
        response = client.post(
            f"/api/incidents/{incident_id}/rca",
            headers=headers,
            json={"use_llm": True},
        )
    finally:
        app.dependency_overrides.pop(get_ollama_client, None)
    assert response.status_code == 201, response.text
    report = response.json()
    assert report["method"] == "heuristic+ollama"
    assert report["llm"]["used"] is True
    assert report["llm"]["narrative"] == "Fake AI RCA."
    assert report["llm"]["model"] == "llama3.2:3b"


def test_incident_rca_ollama_down_still_returns_heuristic(
    client, fake_opensearch
):
    headers = _auth(_token(client))
    demo = client.post("/api/incidents/demo", headers=headers).json()
    incident_id = demo["incident"]["id"]

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    app.dependency_overrides[get_ollama_client] = lambda: _ollama(refuse)
    try:
        response = client.post(
            f"/api/incidents/{incident_id}/rca",
            headers=headers,
            json={"use_llm": True},
        )
    finally:
        app.dependency_overrides.pop(get_ollama_client, None)
    assert response.status_code == 201, response.text
    report = response.json()
    assert report["method"] == "heuristic"
    assert report["llm"]["status"] == "unavailable"
    assert report["llm"]["narrative"] is None
    assert report["candidates"]


def test_rca_from_correlation_and_honest_404(client, fake_opensearch):
    headers = _auth(_token(client))
    # Seed demo logs directly into the fake OpenSearch.
    docs = [
        entry_to_document(e) for e in demo_scenario_entries("corr-rca-1")
    ]
    client_os = OpenSearchClient(
        base_url="http://opensearch:9200",
        transport=httpx.MockTransport(fake_opensearch.handler),
    )
    client_os.index_entries(docs)

    response = client.post(
        "/api/rca/from-correlation",
        headers=headers,
        json={"correlation_id": "corr-rca-1", "use_llm": False},
    )
    assert response.status_code == 201, response.text
    assert response.json()["incident_id"] is None
    assert response.json()["candidates"]

    missing = client.post(
        "/api/rca/from-correlation",
        headers=headers,
        json={"correlation_id": "corr-does-not-exist"},
    )
    assert missing.status_code == 404


def test_rca_unknown_incident_404(client):
    headers = _auth(_token(client))
    assert (
        client.post("/api/incidents/999999/rca", headers=headers, json={})
        .status_code
        == 404
    )
    assert client.get("/api/incidents/999999/rca", headers=headers).status_code == 404


# --- Database monitoring wiring -------------------------------------------------


def _prom_client(handler) -> PrometheusClient:
    return PrometheusClient(
        base_url="http://prometheus:9090",
        transport=httpx.MockTransport(handler),
    )


def _vector(value: float) -> dict:
    return {
        "status": "success",
        "data": {"result": [{"metric": {}, "value": [0, str(value)]}]},
    }


def test_database_metrics_from_exporter_series():
    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params.get("query", "")
        if query == "pg_up":
            return httpx.Response(200, json=_vector(1))
        if "numbackends" in query:
            return httpx.Response(200, json=_vector(12))
        if "max_connections" in query:
            return httpx.Response(200, json=_vector(100))
        if "size_bytes" in query:
            return httpx.Response(200, json=_vector(50_000_000))
        if "xact" in query:
            return httpx.Response(200, json=_vector(3.5))
        if "blks" in query:
            return httpx.Response(200, json=_vector(99.1))
        return httpx.Response(200, json=_vector(0))

    metrics = build_database_metrics(_prom_client(handler))
    assert metrics.available is True
    assert metrics.up is True
    assert metrics.active_connections == 12
    assert metrics.max_connections == 100
    assert metrics.cache_hit_ratio_percent == 99.1


def test_database_metrics_absent_exporter_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"status": "success", "data": {"result": []}}
        )

    metrics = build_database_metrics(_prom_client(handler))
    assert metrics.available is False
    assert metrics.up is None
    assert metrics.active_connections is None


def test_database_alerts_down_and_connections():
    down = evaluate_alerts(
        HostMetrics(), [], DatabaseMetrics(available=True, up=False)
    )
    assert any(a.name == "DatabaseDown" and a.severity == "critical" for a in down)

    busy = evaluate_alerts(
        HostMetrics(),
        [],
        DatabaseMetrics(
            available=True, up=True,
            active_connections=95, max_connections=100,
        ),
    )
    assert any(a.name == "DatabaseHighConnections" for a in busy)

    healthy = evaluate_alerts(
        HostMetrics(),
        [],
        DatabaseMetrics(
            available=True, up=True,
            active_connections=10, max_connections=100,
        ),
    )
    assert healthy == []
