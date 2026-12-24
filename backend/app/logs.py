"""Phase 3 log intelligence: correlation IDs, structured logs, OpenSearch.

Every HTTP request gets a correlation ID (accepted from the
X-Correlation-ID header or generated), echoed on the response and stamped
on a structured JSON log line. Log lines are shipped best-effort to
OpenSearch without ever blocking or failing the request.

The log APIs let any service ingest entries, search the centralised logs,
and reconstruct a cross-service timeline for one correlation ID — the
foundation for OpsPilot's incident correlation. If OpenSearch is
unreachable, reads report an honest "unavailable" state and writes fail
with 503; stored data is never pretended.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from .config import settings
from .schemas import (
    CorrelationSummary,
    LogEntryIn,
    LogEntryOut,
    LogLevel,
)

CORRELATION_HEADER = "X-Correlation-ID"
SERVICE_NAME = "opspilot-backend"
INDEX_PREFIX = "opspilot-logs"
INDEX_PATTERN = f"{INDEX_PREFIX}-*"

# Correlation IDs are echoed into headers and log documents, so only accept
# a conservative shape from clients; anything else is replaced.
_SAFE_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

correlation_id_var: ContextVar[str | None] = ContextVar(
    "opspilot_correlation_id", default=None
)

# Best-effort shipping bookkeeping: failures are swallowed so requests
# never fail because OpenSearch is down, but they are counted.
shipping_failures = 0
_shipping_tasks: set[asyncio.Task] = set()


def new_correlation_id() -> str:
    return str(uuid.uuid4())


def sanitise_correlation_id(value: str | None) -> str:
    if value and _SAFE_CORRELATION_ID.match(value.strip()):
        return value.strip()
    return new_correlation_id()


def index_name_for(timestamp: datetime) -> str:
    return f"{INDEX_PREFIX}-{timestamp.strftime('%Y.%m.%d')}"


class OpenSearchError(Exception):
    """OpenSearch could not be reached or rejected the request."""


@dataclass
class OpenSearchClient:
    """Minimal OpenSearch HTTP client; transport injectable for tests."""

    base_url: str
    timeout: float = 3.0
    transport: httpx.BaseTransport | None = None
    _ensured_indexes: set[str] = field(default_factory=set)

    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        url = f"{self.base_url.rstrip('/')}{path}"
        try:
            # trust_env=False: OpenSearch is internal, never via proxy env.
            with httpx.Client(
                timeout=self.timeout, transport=self.transport, trust_env=False
            ) as client:
                return client.request(method, url, **kwargs)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise OpenSearchError(
                f"Could not reach OpenSearch at {self.base_url}: {exc}"
            ) from exc

    def ensure_index(self, index: str) -> None:
        """Create the daily index with explicit mappings, once per process."""
        if index in self._ensured_indexes:
            return
        response = self._request(
            "PUT",
            f"/{index}",
            json={
                "settings": {"number_of_shards": 1, "number_of_replicas": 0},
                "mappings": {
                    "properties": {
                        "timestamp": {"type": "date"},
                        "service": {"type": "keyword"},
                        "level": {"type": "keyword"},
                        "message": {"type": "text"},
                        "correlation_id": {"type": "keyword"},
                        # Explicit types for well-known metadata fields.
                        # Without these, OpenSearch dynamically maps
                        # duration_ms from whichever document arrives
                        # first: request logs send a float (e.g. 12.34),
                        # demo entries sent ints, and indexing then fails
                        # with "mapper [metadata.duration_ms] cannot be
                        # changed from type [float] to [long]" (CI run #7).
                        "metadata": {
                            "type": "object",
                            "enabled": True,
                            "properties": {
                                "duration_ms": {"type": "float"},
                                "status_code": {"type": "long"},
                                "demo": {"type": "boolean"},
                                "scenario": {"type": "keyword"},
                                "method": {"type": "keyword"},
                                "path": {"type": "keyword"},
                                "route": {"type": "keyword"},
                                "status": {"type": "long"},
                            },
                        },
                    }
                },
            },
        )
        if response.status_code in (200, 201):
            self._ensured_indexes.add(index)
            return
        # Another writer may have created it first — that is fine.
        if "resource_already_exists_exception" in response.text:
            self._ensured_indexes.add(index)
            return
        raise OpenSearchError(
            f"OpenSearch rejected index creation for {index} "
            f"({response.status_code}): {response.text[:200]}"
        )

    def index_entries(self, entries: list[dict]) -> int:
        """Bulk-index documents (grouped by daily index). Returns count."""
        if not entries:
            return 0
        lines: list[str] = []
        for entry in entries:
            timestamp = entry["timestamp"]
            if isinstance(timestamp, str):
                timestamp = datetime.fromisoformat(timestamp)
            index = index_name_for(timestamp)
            self.ensure_index(index)
            lines.append(json.dumps({"index": {"_index": index}}))
            lines.append(json.dumps(entry, default=str))
        # refresh=true: volumes here are small and demo/search must see
        # entries immediately; revisit if ingest volume grows.
        response = self._request(
            "POST",
            "/_bulk?refresh=true",
            content="\n".join(lines) + "\n",
            headers={"Content-Type": "application/x-ndjson"},
        )
        if response.status_code >= 400:
            raise OpenSearchError(
                f"OpenSearch bulk index failed ({response.status_code}): "
                f"{response.text[:200]}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise OpenSearchError("OpenSearch returned invalid JSON") from exc
        if payload.get("errors"):
            failed = [
                item["index"].get("error", {})
                for item in payload.get("items", [])
                if item.get("index", {}).get("error")
            ]
            raise OpenSearchError(f"OpenSearch failed to index entries: {failed[:1]}")
        return len(entries)

    def search(self, body: dict) -> list[LogEntryOut]:
        response = self._request("POST", f"/{INDEX_PATTERN}/_search", json=body)
        if response.status_code == 404 and "index_not_found" in response.text:
            # OpenSearch is up but nothing has been ingested yet.
            return []
        if response.status_code >= 400:
            raise OpenSearchError(
                f"OpenSearch search failed ({response.status_code}): "
                f"{response.text[:200]}"
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise OpenSearchError("OpenSearch returned invalid JSON") from exc
        hits = ((payload.get("hits") or {}).get("hits")) or []
        entries: list[LogEntryOut] = []
        for hit in hits:
            source = hit.get("_source") or {}
            try:
                entries.append(LogEntryOut.model_validate(source))
            except Exception:
                continue  # Skip malformed documents rather than failing.
        return entries


def default_client() -> OpenSearchClient:
    return OpenSearchClient(base_url=settings.opensearch_url)


def normalise_metadata(metadata: dict | None) -> dict:
    """Coerce well-known metadata fields to their mapped types.

    OpenSearch rejects a document whose field type conflicts with the
    index mapping, so an int duration_ms must become a float before
    indexing (request logs already send floats). Unknown fields pass
    through untouched.
    """
    normalised = dict(metadata or {})
    duration = normalised.get("duration_ms")
    if isinstance(duration, (int, float)) and not isinstance(duration, bool):
        normalised["duration_ms"] = float(duration)
    for key in ("status_code", "status"):
        value = normalised.get(key)
        if isinstance(value, float) and value.is_integer():
            normalised[key] = int(value)
    return normalised


def entry_to_document(entry: LogEntryIn) -> dict:
    timestamp = entry.timestamp or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return {
        "timestamp": timestamp.isoformat(),
        "service": entry.service,
        "level": entry.level.value,
        "message": entry.message,
        "correlation_id": entry.correlation_id or correlation_id_var.get(),
        "metadata": normalise_metadata(entry.metadata),
    }


def build_search_body(
    *,
    q: str | None = None,
    service: str | None = None,
    level: str | None = None,
    correlation_id: str | None = None,
    limit: int = 50,
    ascending: bool = False,
) -> dict:
    filters: list[dict] = []
    if service:
        filters.append({"term": {"service": service}})
    if level:
        filters.append({"term": {"level": level}})
    if correlation_id:
        filters.append({"term": {"correlation_id": correlation_id}})
    must: list[dict] = []
    if q:
        must.append({"match": {"message": q}})
    query: dict = {"bool": {}}
    if must:
        query["bool"]["must"] = must
    if filters:
        query["bool"]["filter"] = filters
    if not must and not filters:
        query = {"match_all": {}}
    return {
        "query": query,
        "size": max(1, min(limit, 200)),
        "sort": [{"timestamp": {"order": "asc" if ascending else "desc"}}],
    }


def summarise_timeline(
    correlation_id: str, entries: list[LogEntryOut]
) -> tuple[list[LogEntryOut], CorrelationSummary]:
    """Pure aggregation: order entries and summarise the cross-service span."""
    ordered = sorted(entries, key=lambda e: e.timestamp)
    services: list[str] = []
    for entry in ordered:
        if entry.service not in services:
            services.append(entry.service)
    errors = sum(1 for e in ordered if e.level in (LogLevel.error, LogLevel.critical))
    warnings = sum(1 for e in ordered if e.level == LogLevel.warning)
    first = ordered[0].timestamp if ordered else None
    last = ordered[-1].timestamp if ordered else None
    duration_ms = (
        round((last - first).total_seconds() * 1000, 1)
        if first is not None and last is not None
        else None
    )
    summary = CorrelationSummary(
        correlation_id=correlation_id,
        total_entries=len(ordered),
        services=services,
        error_count=errors,
        warning_count=warnings,
        first_timestamp=first,
        last_timestamp=last,
        duration_ms=duration_ms,
    )
    return ordered, summary


def demo_scenario_entries(
    correlation_id: str, base: datetime | None = None
) -> list[LogEntryIn]:
    """The payment API 504 walkthrough, clearly marked as demo data."""
    base = base or datetime.now(timezone.utc)
    steps = [
        (0, "api-gateway", LogLevel.info,
         "Received POST /payments, routing to payment-api", {"status_code": None}),
        (45, "payment-api", LogLevel.info,
         "Validating payment request and reserving funds", {}),
        (120, "order-service", LogLevel.info,
         "Order lookup complete, confirming inventory", {}),
        (850, "payment-api", LogLevel.warning,
         "Downstream order-service response is slow (730ms)", {"duration_ms": 730}),
        (3050, "order-service", LogLevel.error,
         "Database query timed out after 3000ms waiting for postgres", {"duration_ms": 3000}),
        (3120, "payment-api", LogLevel.error,
         "Upstream order-service timed out; returning HTTP 504 to caller",
         {"status_code": 504, "duration_ms": 3075}),
        (3145, "api-gateway", LogLevel.error,
         "POST /payments completed with HTTP 504 Gateway Timeout",
         {"status_code": 504, "duration_ms": 3145}),
    ]
    return [
        LogEntryIn(
            service=service,
            level=level,
            message=message,
            correlation_id=correlation_id,
            timestamp=base + timedelta(milliseconds=offset),
            metadata={"demo": True, "scenario": "payment_504", **extra},
        )
        for offset, service, level, message, extra in steps
    ]


def _ship(document: dict) -> None:
    """Fire-and-forget shipping; runs in a thread, never raises."""
    global shipping_failures
    try:
        client = OpenSearchClient(base_url=settings.opensearch_url, timeout=1.0)
        client.index_entries([document])
    except Exception:
        shipping_failures += 1


class CorrelationMiddleware(BaseHTTPMiddleware):
    """Correlation ID + structured JSON request log + best-effort shipping."""

    async def dispatch(self, request: Request, call_next):
        correlation_id = sanitise_correlation_id(
            request.headers.get(CORRELATION_HEADER)
        )
        token = correlation_id_var.set(correlation_id)
        start = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            correlation_id_var.reset(token)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers[CORRELATION_HEADER] = correlation_id

        if request.url.path != "/metrics":
            route = request.scope.get("route")
            route_path = getattr(route, "path", None) or request.url.path
            level = (
                LogLevel.error
                if response.status_code >= 500
                else LogLevel.warning
                if response.status_code >= 400
                else LogLevel.info
            )
            document = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "service": SERVICE_NAME,
                "level": level.value,
                "message": (
                    f"{request.method} {route_path} -> {response.status_code} "
                    f"({duration_ms}ms)"
                ),
                "correlation_id": correlation_id,
                "metadata": {
                    "method": request.method,
                    "path": request.url.path,
                    "route": route_path,
                    "status": response.status_code,
                    "duration_ms": duration_ms,
                },
            }
            print(json.dumps(document), file=sys.stdout, flush=True)
            # Health checks would flood the index; they are logged to
            # stdout above but not shipped.
            if settings.log_shipping_enabled and request.url.path != "/health":
                task = asyncio.create_task(asyncio.to_thread(_ship, document))
                _shipping_tasks.add(task)
                task.add_done_callback(_shipping_tasks.discard)
        return response
