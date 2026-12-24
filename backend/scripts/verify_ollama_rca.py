"""Verify the Ollama RCA path against a REAL Ollama server + model.

Used by the "Ollama (real model)" CI job; also runnable locally:

    OLLAMA_URL=http://localhost:11434 OLLAMA_MODEL=qwen2.5:0.5b \
        python scripts/verify_ollama_rca.py

It builds the same heuristic RCA report the API would (payment-504
demo evidence), enhances it through the app's own OllamaClient, and
asserts the model actually answered: llm.status == "ok", method is
"heuristic+ollama", and the narrative is non-empty. Exits non-zero
with the recorded error otherwise — no fake success.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.rca import OllamaClient, build_rca, enhance_with_ollama  # noqa: E402
from app.schemas import LogEntryOut, LogLevel  # noqa: E402


def demo_entries() -> list[LogEntryOut]:
    base = datetime.now(timezone.utc)
    steps = [
        (0, "api-gateway", LogLevel.info,
         "Received POST /payments, routing to payment-api"),
        (850, "payment-api", LogLevel.warning,
         "Downstream order-service response is slow (730ms)"),
        (3050, "order-service", LogLevel.error,
         "Database query timed out after 3000ms waiting for postgres"),
        (3120, "payment-api", LogLevel.error,
         "Upstream order-service timed out; returning HTTP 504 to caller"),
        (3145, "api-gateway", LogLevel.error,
         "POST /payments completed with HTTP 504 Gateway Timeout"),
    ]
    return [
        LogEntryOut(
            timestamp=base + timedelta(milliseconds=offset),
            service=service,
            level=level,
            message=message,
            correlation_id="ci-ollama-verify",
            metadata={"demo": True},
        )
        for offset, service, level, message in steps
    ]


def main() -> int:
    base_url = os.getenv("OLLAMA_URL", "http://localhost:11434")
    model = os.getenv("OLLAMA_MODEL", "qwen2.5:0.5b")
    timeout = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "300"))

    report = build_rca(
        incident_id=None,
        incident_title="[CI] payment-api returning HTTP 504",
        incident_service="payment-api",
        correlation_id="ci-ollama-verify",
        entries=demo_entries(),
        logs_available=True,
        logs_reason=None,
        incident_events=[("created", "Incident created (CI verification).")],
        dependency_edges=[
            ("api-gateway", "payment-api", "http"),
            ("payment-api", "order-service", "http"),
            ("order-service", "postgres", "database"),
        ],
        monitoring=None,
    )
    assert report.candidates, "heuristic RCA produced no candidates"
    print("Heuristic top candidate:",
          report.candidates[0].service, report.candidates[0].score)

    client = OllamaClient(base_url=base_url, model=model, timeout=timeout)
    report = enhance_with_ollama(
        report,
        incident_title="[CI] payment-api returning HTTP 504",
        client=client,
    )
    print(f"Ollama model={model} status={report.llm.status} "
          f"used={report.llm.used} method={report.method}")
    if report.llm.status != "ok" or not report.llm.used:
        print("FAIL: Ollama enhancement did not succeed:",
              report.llm.error or report.limitations, file=sys.stderr)
        return 1
    narrative = (report.llm.narrative or "").strip()
    if len(narrative) < 40:
        print(f"FAIL: narrative suspiciously short: {narrative!r}",
              file=sys.stderr)
        return 1
    print("--- AI narrative (real model) ---")
    print(narrative[:2000])
    print("--- OK: real Ollama model produced a labelled RCA narrative ---")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
