"""Phase 5 root-cause analysis: evidence first, AI second.

OpsPilot's differentiator is cross-service incident correlation, and RCA
is where it pays off. This module assembles *evidence* from everything
OpsPilot already knows — the correlation-ID log timeline (Phase 3), the
incident timeline (Phase 4), the service dependency graph (Phase 4) and
the Prometheus monitoring summary (Phase 2, incl. database metrics) —
then ranks candidate root causes with a deterministic, explainable
heuristic. That heuristic always runs and needs no external service.

Ollama (local LLM) is an optional enhancement on top: when enabled and
reachable, the assembled evidence is sent to the model and its narrative
is attached to the report, clearly labelled as AI-generated. When
Ollama is disabled, unreachable, slow, or returns nonsense, the report
says so and the heuristic result stands on its own. AI output is never
fabricated, and the heuristic ranking is never silently replaced by the
model's opinion.
"""

from __future__ import annotations

import json
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

from .schemas import (
    LogEntryOut,
    LogLevel,
    MonitoringSummaryOut,
    RcaCandidate,
    RcaEvidenceItem,
    RcaLlmStatus,
    RcaReportOut,
)

# Message fragments that point at a concrete failure mode, with the
# follow-up check an engineer would run next. Matched case-insensitively
# against error/warning log messages.
FAILURE_SIGNALS: list[tuple[tuple[str, ...], str, str]] = [
    (
        ("timed out", "timeout", "deadline exceeded"),
        "timeout waiting on a downstream dependency",
        "Check the downstream service/database latency and connection pool saturation",
    ),
    (
        ("connection refused", "connection reset", "econnrefused", "unreachable"),
        "connection failure to a dependency",
        "Check whether the dependency process is up and accepting connections",
    ),
    (
        ("pool", "too many connections", "max_connections", "remaining connection slots"),
        "connection pool exhaustion",
        "Check active vs max database connections and long-running transactions",
    ),
    (
        ("deadlock", "lock wait", "could not obtain lock"),
        "database lock contention / deadlock",
        "Inspect pg_locks / long-running transactions holding row locks",
    ),
    (
        ("out of memory", "oom", "killed process", "memory limit"),
        "out-of-memory kill / memory pressure",
        "Check container memory limits and recent memory growth",
    ),
    (
        ("no space", "disk full", "enospc"),
        "disk exhaustion",
        "Check disk usage and log/volume growth on the host",
    ),
    (
        ("504", "gateway timeout", "502", "bad gateway"),
        "gateway timeout from an upstream service",
        "Trace which upstream hop exceeded its timeout budget",
    ),
    (
        ("503", "service unavailable", "overloaded", "too many requests", "429"),
        "dependency unavailable or overloaded",
        "Check dependency health, replica count and rate limits",
    ),
    (
        ("slow", "latency", "duration_ms"),
        "elevated downstream latency",
        "Compare downstream latency against its normal baseline",
    ),
]

# Phrases showing a service is *reporting* someone else's failure rather
# than failing itself (symptom, not cause).
SYMPTOM_PHRASES = (
    "upstream",
    "downstream",
    "returning http 504",
    "returning 504",
    "completed with http 504",
    "completed with 504",
    "timed out waiting",
    "response is slow",
)


@dataclass
class OllamaClient:
    """Minimal client for Ollama's /api/generate. Transport injectable."""

    base_url: str
    model: str = "llama3.2:3b"
    timeout: float = 60.0
    transport: httpx.BaseTransport | None = None

    def generate(self, prompt: str) -> str:
        """Return the model's text, or raise OllamaError with the reason."""
        url = f"{self.base_url.rstrip('/')}/api/generate"
        try:
            with httpx.Client(
                timeout=self.timeout, transport=self.transport, trust_env=False
            ) as client:
                response = client.post(
                    url,
                    json={"model": self.model, "prompt": prompt, "stream": False},
                )
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise OllamaError(
                f"Could not reach Ollama at {self.base_url}: {exc}"
            ) from exc
        except ValueError as exc:
            raise OllamaError(
                f"Ollama at {self.base_url} returned invalid JSON"
            ) from exc
        text = payload.get("response") if isinstance(payload, dict) else None
        if not isinstance(text, str) or not text.strip():
            raise OllamaError(
                "Ollama returned an empty response "
                f"(is model '{self.model}' pulled? try: ollama pull {self.model})"
            )
        return text.strip()


class OllamaError(Exception):
    """Ollama could not be used; the heuristic RCA still stands."""


def downstream_depths(
    edges: list[tuple[str, str]], roots: list[str]
) -> dict[str, int]:
    """BFS depth of each service downstream of the roots (root = 0).

    Edge (a, b) means "a depends on b", so b is downstream of a. Deeper
    services are closer to the infrastructure and, when they error first,
    more likely to be the cause than the entry point that reported it.
    """
    adjacency: dict[str, list[str]] = defaultdict(list)
    for service, depends_on in edges:
        adjacency[service].append(depends_on)
    depths: dict[str, int] = {}
    queue: deque[tuple[str, int]] = deque()
    for root in roots:
        if root and root not in depths:
            depths[root] = 0
            queue.append((root, 0))
    while queue:
        node, depth = queue.popleft()
        for nxt in adjacency.get(node, []):
            if nxt not in depths:
                depths[nxt] = depth + 1
                queue.append((nxt, depth + 1))
    return depths


def _signals_for(message: str) -> list[tuple[str, str]]:
    lowered = message.lower()
    return [
        (label, check)
        for fragments, label, check in FAILURE_SIGNALS
        if any(fragment in lowered for fragment in fragments)
    ]


def _is_symptom(message: str) -> bool:
    lowered = message.lower()
    return any(phrase in lowered for phrase in SYMPTOM_PHRASES)


def build_rca(
    *,
    incident_id: int | None,
    incident_title: str,
    incident_service: str,
    correlation_id: str | None,
    entries: list[LogEntryOut],
    logs_available: bool,
    logs_reason: str | None,
    incident_events: list[tuple[str, str]],
    dependency_edges: list[tuple[str, str, str]],
    monitoring: MonitoringSummaryOut | None,
) -> RcaReportOut:
    """Deterministic evidence assembly + candidate ranking. Pure function.

    Inputs are whatever the caller could gather; missing sources degrade
    the report honestly (listed in `limitations`) instead of blocking it.
    """
    ordered = sorted(entries, key=lambda e: e.timestamp)
    errors = [e for e in ordered if e.level in (LogLevel.error, LogLevel.critical)]
    warnings = [e for e in ordered if e.level == LogLevel.warning]
    edges = [(s, d) for s, d, _kind in dependency_edges]
    roots = [incident_service] if incident_service else (
        [ordered[0].service] if ordered else []
    )
    depths = downstream_depths(edges, roots)

    evidence: list[RcaEvidenceItem] = []
    limitations: list[str] = []
    scores: dict[str, float] = defaultdict(float)
    reasons: dict[str, list[str]] = defaultdict(list)
    checks: dict[str, list[str]] = defaultdict(list)

    def add_score(service: str, points: float, reason: str) -> None:
        if not service:
            return
        scores[service] += points
        if reason not in reasons[service]:
            reasons[service].append(reason)

    # --- Log evidence -------------------------------------------------------
    if not logs_available:
        limitations.append(
            "Log timeline unavailable"
            + (f" ({logs_reason})" if logs_reason else "")
            + " — ranking is based on incident/dependency/monitoring data only."
        )
    if logs_available and correlation_id and not ordered:
        limitations.append(
            f"No log entries found for correlation ID {correlation_id}."
        )
    if not correlation_id:
        limitations.append(
            "Incident has no correlation ID, so no cross-service log "
            "timeline could be attached."
        )

    if ordered:
        services_in_order: list[str] = []
        for entry in ordered:
            if entry.service not in services_in_order:
                services_in_order.append(entry.service)
        span_ms = (
            (ordered[-1].timestamp - ordered[0].timestamp).total_seconds() * 1000
        )
        evidence.append(
            RcaEvidenceItem(
                kind="log_timeline",
                title=(
                    f"{len(ordered)} log entries across "
                    f"{' → '.join(services_in_order)} ({span_ms:.0f}ms span)"
                ),
                detail=(
                    f"{len(errors)} errors, {len(warnings)} warnings"
                    + (
                        f" for correlation ID {correlation_id}."
                        if correlation_id
                        else "."
                    )
                ),
            )
        )

    first_error = errors[0] if errors else None
    if first_error is not None:
        evidence.append(
            RcaEvidenceItem(
                kind="first_error",
                title=f"First error: [{first_error.service}] {first_error.message}",
                detail=(
                    "The earliest error in the timeline is usually closest "
                    "to the cause; later errors are often propagation."
                ),
                service=first_error.service,
                timestamp=first_error.timestamp,
            )
        )
        add_score(
            first_error.service,
            30,
            "Logged the first error in the correlation timeline",
        )

    errors_by_service: dict[str, list[LogEntryOut]] = defaultdict(list)
    for entry in errors:
        errors_by_service[entry.service].append(entry)
    for service, service_errors in errors_by_service.items():
        add_score(
            service,
            min(20.0, 5.0 * len(service_errors)),
            f"{len(service_errors)} error(s) in the timeline",
        )
        for entry in service_errors:
            for label, check in _signals_for(entry.message):
                add_score(service, 12, f"Error indicates {label}")
                if check not in checks[service]:
                    checks[service].append(check)
            if _is_symptom(entry.message) and first_error is not None \
                    and entry.service != first_error.service:
                add_score(
                    service,
                    -12,
                    "Error reads as reporting an upstream/downstream "
                    "failure (symptom, not origin)",
                )
        evidence.append(
            RcaEvidenceItem(
                kind="service_errors",
                title=f"{service}: {len(service_errors)} error(s)",
                detail="; ".join(e.message for e in service_errors[:3]),
                service=service,
                timestamp=service_errors[0].timestamp,
            )
        )

    for entry in warnings:
        # A warning in a service that later errors (or whose downstream
        # errors) is an early signal worth surfacing.
        evidence.append(
            RcaEvidenceItem(
                kind="warning",
                title=f"Warning: [{entry.service}] {entry.message}",
                detail="Warnings before the first error often mark where "
                "the failure started developing.",
                service=entry.service,
                timestamp=entry.timestamp,
            )
        )
        add_score(entry.service, 6, "Warning logged before/at failure time")
        for label, check in _signals_for(entry.message):
            add_score(entry.service, 6, f"Warning indicates {label}")
            if check not in checks[entry.service]:
                checks[entry.service].append(check)

    # --- Dependency graph evidence ------------------------------------------
    if dependency_edges:
        chain = "; ".join(f"{s} → {d} ({k})" for s, d, k in dependency_edges)
        evidence.append(
            RcaEvidenceItem(
                kind="dependency_graph",
                title="Known dependency graph",
                detail=chain,
            )
        )
        for service, depth in depths.items():
            if depth > 0 and service in errors_by_service:
                add_score(
                    service,
                    min(15.0, 5.0 * depth),
                    f"Downstream dependency (depth {depth}) of the "
                    "affected service and itself erroring",
                )
    else:
        limitations.append(
            "No service dependencies are mapped yet, so downstream depth "
            "could not be factored into the ranking."
        )

    # A dependency named in an error message (e.g. "waiting for postgres")
    # implicates that dependency even if it logged nothing itself.
    known_services = set(depths) | {d for _s, d in edges} | {s for s, _d in edges}
    for entry in errors:
        lowered = entry.message.lower()
        for service in known_services:
            if service != entry.service and service.lower() in lowered:
                add_score(
                    service,
                    18,
                    f"Named in {entry.service}'s error: \"{entry.message}\"",
                )
                evidence.append(
                    RcaEvidenceItem(
                        kind="named_dependency",
                        title=f"{entry.service} error names {service}",
                        detail=entry.message,
                        service=service,
                        timestamp=entry.timestamp,
                    )
                )

    # --- Incident timeline evidence -----------------------------------------
    for event_type, message in incident_events:
        evidence.append(
            RcaEvidenceItem(
                kind="incident_event",
                title=f"Incident timeline: {event_type}",
                detail=message,
            )
        )

    # --- Monitoring evidence --------------------------------------------------
    monitoring_available = bool(monitoring and monitoring.available)
    if monitoring is None or not monitoring.available:
        limitations.append(
            "Prometheus monitoring summary unavailable at RCA time; "
            "host/database saturation could not be checked."
        )
    else:
        host = monitoring.host
        evidence.append(
            RcaEvidenceItem(
                kind="monitoring",
                title="Host metrics at RCA time",
                detail=(
                    f"CPU {host.cpu_percent}%, memory {host.memory_percent}%, "
                    f"disk {host.disk_percent}% (None = no data yet)."
                ),
            )
        )
        for alert in monitoring.alerts:
            evidence.append(
                RcaEvidenceItem(
                    kind="alert",
                    title=f"Active alert {alert.name} ({alert.severity})",
                    detail=alert.message,
                )
            )
            lowered = alert.message.lower()
            for service in known_services:
                if service.lower() in lowered:
                    add_score(service, 10, f"Named in active alert {alert.name}")
        database = monitoring.database
        if database.available:
            evidence.append(
                RcaEvidenceItem(
                    kind="database",
                    title="Database (PostgreSQL exporter) at RCA time",
                    detail=(
                        f"up={database.up}, active connections="
                        f"{database.active_connections}, max connections="
                        f"{database.max_connections}, cache hit ratio="
                        f"{database.cache_hit_ratio_percent}%."
                    ),
                )
            )
            if database.up is False:
                for service in known_services:
                    if "postgres" in service.lower() or "db" in service.lower():
                        add_score(service, 25, "PostgreSQL exporter reports database down")
        else:
            limitations.append(
                "Database metrics unavailable (postgres-exporter not "
                "scraped yet or no data)."
            )

    # The incident's own service is where impact was seen; small prior so
    # it appears as a candidate even with thin evidence, clearly labelled.
    if incident_service:
        add_score(incident_service, 5, "Service recorded on the incident")

    candidates: list[RcaCandidate] = []
    for service, raw_score in scores.items():
        score = max(0.0, min(100.0, raw_score))
        confidence = (
            "high" if score >= 55 else "medium" if score >= 30 else "low"
        )
        candidates.append(
            RcaCandidate(
                service=service,
                score=round(score, 1),
                confidence=confidence,
                reasons=reasons[service],
                suggested_checks=checks[service],
            )
        )
    candidates.sort(key=lambda c: c.score, reverse=True)

    if candidates and candidates[0].score > 0:
        top = candidates[0]
        most_likely = (
            f"{top.service} — {top.reasons[0].lower()}"
            if top.reasons
            else top.service
        )
        summary = (
            f"Most likely root cause: {most_likely}. "
            f"Confidence {top.confidence} (score {top.score:.0f}/100) from "
            f"{len(evidence)} evidence item(s)"
            + (
                f" across {len(ordered)} correlated log entries."
                if ordered
                else " (no log timeline attached)."
            )
        )
    else:
        most_likely = "Insufficient evidence to name a root cause"
        summary = (
            "No candidate root cause could be ranked from the available "
            "evidence. Attach a correlation ID with logs, map service "
            "dependencies, and ensure Prometheus/OpenSearch are reachable, "
            "then re-run RCA."
        )
        limitations.append("Ranking produced no scored candidates.")

    return RcaReportOut(
        incident_id=incident_id,
        correlation_id=correlation_id,
        generated_at=datetime.now(timezone.utc),
        method="heuristic",
        summary=summary,
        most_likely_cause=most_likely,
        candidates=candidates,
        evidence=evidence,
        logs_available=logs_available,
        log_entries_considered=len(ordered),
        monitoring_available=monitoring_available,
        llm=RcaLlmStatus(enabled=False, used=False, status="not_requested"),
        limitations=limitations,
    )


def build_llm_prompt(report: RcaReportOut, incident_title: str) -> str:
    """Prompt containing ONLY assembled evidence; model must not invent."""
    evidence_lines = "\n".join(
        f"- [{item.kind}] {item.title}: {item.detail}" for item in report.evidence
    ) or "- (no evidence items)"
    candidate_lines = "\n".join(
        f"- {c.service}: score {c.score:.0f}/100 ({c.confidence}); "
        + "; ".join(c.reasons)
        for c in report.candidates
    ) or "- (no candidates)"
    return (
        "You are an SRE assistant writing a root-cause analysis for an "
        "incident. Use ONLY the evidence below. Do not invent metrics, "
        "services, timestamps or events that are not listed. If the "
        "evidence is insufficient, say so explicitly.\n\n"
        f"Incident: {incident_title}\n"
        f"Correlation ID: {report.correlation_id or 'none'}\n\n"
        f"Evidence:\n{evidence_lines}\n\n"
        f"Heuristic candidate ranking (deterministic, from OpsPilot):\n"
        f"{candidate_lines}\n\n"
        "Write a concise RCA with exactly these sections:\n"
        "1. Most likely root cause (one or two sentences, citing evidence)\n"
        "2. How the failure propagated across services\n"
        "3. What to check next (concrete commands/metrics, max 5)\n"
        "4. Confidence and what evidence is missing\n"
    )


def enhance_with_ollama(
    report: RcaReportOut,
    *,
    incident_title: str,
    client: OllamaClient,
) -> RcaReportOut:
    """Attach an AI narrative, or record honestly why it is absent.

    Never raises: any Ollama failure leaves the heuristic report intact
    with llm.status explaining the degradation.
    """
    report.llm = RcaLlmStatus(
        enabled=True, used=False, model=client.model, status="pending"
    )
    try:
        narrative = client.generate(build_llm_prompt(report, incident_title))
    except OllamaError as exc:
        report.llm = RcaLlmStatus(
            enabled=True,
            used=False,
            model=client.model,
            status="unavailable",
            error=str(exc),
        )
        report.limitations.append(
            "Ollama enhancement unavailable; heuristic RCA only. "
            f"Reason: {exc}"
        )
        return report
    report.method = "heuristic+ollama"
    report.llm = RcaLlmStatus(
        enabled=True,
        used=True,
        model=client.model,
        status="ok",
        narrative=narrative,
    )
    return report


def report_to_json(report: RcaReportOut) -> str:
    return json.dumps(report.model_dump(mode="json"))
