"""Prometheus metrics for the OpsPilot backend itself (GET /metrics).

Uses prometheus-client: the default registry already exports process and
Python runtime metrics; we add HTTP request count and latency labelled by
method, route template (not raw path, to keep label cardinality bounded)
and status code. /metrics itself is excluded so scrapes don't inflate
the counts.
"""

import time

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

HTTP_REQUESTS = Counter(
    "opspilot_http_requests_total",
    "HTTP requests handled by the OpsPilot backend",
    ["method", "route", "status"],
)
HTTP_REQUEST_DURATION = Histogram(
    "opspilot_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "route"],
)


class PrometheusMetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.url.path == "/metrics":
            return await call_next(request)
        start = time.perf_counter()
        response = await call_next(request)
        route = request.scope.get("route")
        route_path = getattr(route, "path", None) or "unmatched"
        HTTP_REQUESTS.labels(request.method, route_path, str(response.status_code)).inc()
        HTTP_REQUEST_DURATION.labels(request.method, route_path).observe(
            time.perf_counter() - start
        )
        return response


def metrics_response() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
