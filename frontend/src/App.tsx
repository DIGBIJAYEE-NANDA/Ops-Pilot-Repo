import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  CorrelationTimeline,
  Incident,
  IncidentDetail,
  IncidentSeverity,
  IncidentStats,
  LogEntry,
  LogSearchResult,
  MonitoringSummary,
  Overview,
  RcaReport,
  ServiceGraph,
  User,
  addIncidentNote,
  createIncident,
  fetchCorrelationTimeline,
  fetchIncident,
  fetchIncidentStats,
  fetchIncidents,
  fetchMe,
  fetchMonitoring,
  fetchIncidentRca,
  fetchOverview,
  generateIncidentRca,
  fetchServiceGraph,
  getToken,
  login,
  register,
  runDemoScenario,
  runIncidentDemo,
  searchLogs,
  setToken,
  updateIncident,
} from "./api";

type AuthMode = "login" | "register";

function AuthScreen({ onAuthed }: { onAuthed: (user: User) => void }) {
  const [mode, setMode] = useState<AuthMode>("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const result =
        mode === "register"
          ? await register(email.trim(), password, fullName.trim())
          : await login(email.trim(), password);
      setToken(result.access_token);
      onAuthed(result.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth-wrap">
      <section className="auth-card">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true" />
          <h1>OpsPilot</h1>
        </div>
        <p className="tagline">
          Centralised observability — infrastructure, logs, incidents and
          evidence-backed root-cause analysis.
        </p>
        <div className="tabs" role="tablist" aria-label="Authentication">
          <button
            type="button"
            className={mode === "login" ? "tab active" : "tab"}
            onClick={() => setMode("login")}
          >
            Log in
          </button>
          <button
            type="button"
            className={mode === "register" ? "tab active" : "tab"}
            onClick={() => setMode("register")}
          >
            Register
          </button>
        </div>
        <form onSubmit={submit} className="auth-form">
          {mode === "register" && (
            <label>
              Full name
              <input
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                autoComplete="name"
                placeholder="Your name"
              />
            </label>
          )}
          <label>
            Email
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              placeholder="you@example.com"
            />
          </label>
          <label>
            Password
            <input
              type="password"
              required
              minLength={mode === "register" ? 8 : 1}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={
                mode === "register" ? "new-password" : "current-password"
              }
              placeholder={
                mode === "register" ? "At least 8 characters" : "Your password"
              }
            />
          </label>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          <button type="submit" className="primary" disabled={busy}>
            {busy
              ? "Please wait…"
              : mode === "register"
                ? "Create account"
                : "Log in"}
          </button>
        </form>
      </section>
    </main>
  );
}

function MetricBar({
  label,
  value,
  threshold,
}: {
  label: string;
  value: number | null;
  threshold: number;
}) {
  const level =
    value === null ? "" : value > threshold ? " danger" : value > threshold - 15 ? " warn" : "";
  return (
    <div className="metric">
      <div className="metric-head">
        <span>{label}</span>
        <span className="metric-value">
          {value === null ? "no data yet" : `${value.toFixed(1)}%`}
        </span>
      </div>
      <div
        className="bar"
        role="meter"
        aria-label={`${label} usage`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={value === null ? undefined : Math.round(value)}
      >
        <div
          className={`bar-fill${level}`}
          style={{ width: `${value === null ? 0 : Math.min(100, value)}%` }}
        />
      </div>
      <p className="muted small">Alert threshold {threshold}%</p>
    </div>
  );
}

function MonitoringPanel({ summary }: { summary: MonitoringSummary | null }) {
  if (!summary) {
    return <p className="muted">Loading monitoring…</p>;
  }
  if (!summary.available) {
    return (
      <div className="error banner" role="alert">
        Monitoring unavailable — Prometheus could not be reached at{" "}
        {summary.prometheus_url}. {summary.reason ?? ""} Start the full stack
        with Docker Compose to enable Phase 2 monitoring; no numbers are shown
        rather than invented ones.
      </div>
    );
  }
  return (
    <>
      <p className="muted small">
        Source: Prometheus at {summary.prometheus_url} · checked{" "}
        {new Date(summary.checked_at).toLocaleTimeString()}
      </p>

      <section className="metric-grid" aria-label="Host metrics">
        <MetricBar
          label="Host CPU"
          value={summary.host.cpu_percent}
          threshold={summary.thresholds.cpu_percent}
        />
        <MetricBar
          label="Host memory"
          value={summary.host.memory_percent}
          threshold={summary.thresholds.memory_percent}
        />
        <MetricBar
          label="Host disk"
          value={summary.host.disk_percent}
          threshold={summary.thresholds.disk_percent}
        />
      </section>

      <h3>Active alerts</h3>
      {summary.alerts.length === 0 ? (
        <p className="muted">No active alerts — all thresholds are within limits.</p>
      ) : (
        <ul className="alert-list">
          {summary.alerts.map((alert, index) => (
            <li key={`${alert.name}-${index}`} className={`alert ${alert.severity}`}>
              <strong>{alert.name}</strong> ({alert.severity}) — {alert.message}
            </li>
          ))}
        </ul>
      )}

      <h3>Scrape targets</h3>
      <ul className="target-list">
        {summary.targets.map((target) => (
          <li key={`${target.job}-${target.instance}`}>
            <span
              className={`dot ${target.health === "up" ? "up" : "down"}`}
              aria-hidden="true"
            />
            <strong>{target.job}</strong>
            <span className="muted">
              {target.instance} · {target.health}
              {target.last_error ? ` · ${target.last_error}` : ""}
            </span>
          </li>
        ))}
        {summary.targets.length === 0 && (
          <li className="muted">No scrape targets reported by Prometheus.</li>
        )}
      </ul>

      <h3>Database (PostgreSQL)</h3>
      {!summary.database?.available ? (
        <p className="muted">
          No database metrics yet — postgres-exporter is not scraped or has
          no data. Numbers are shown only when the exporter reports them.
        </p>
      ) : (
        <ul className="target-list">
          <li>
            <span
              className={`dot ${summary.database.up ? "up" : "down"}`}
              aria-hidden="true"
            />
            <strong>postgres</strong>
            <span className="muted">
              {summary.database.up ? "up" : "DOWN"} · connections{" "}
              {summary.database.active_connections ?? "—"}/
              {summary.database.max_connections ?? "—"} · cache hit{" "}
              {summary.database.cache_hit_ratio_percent ?? "—"}% ·{" "}
              {summary.database.transactions_per_second ?? "—"} txn/s · size{" "}
              {summary.database.database_size_bytes != null
                ? `${(summary.database.database_size_bytes / 1048576).toFixed(1)} MB`
                : "—"}
            </span>
          </li>
        </ul>
      )}

      <h3>Containers</h3>
      {summary.containers.length === 0 ? (
        <p className="muted">
          No container metrics yet — cAdvisor may still be starting, or it is
          not running on this host (see the README’s cAdvisor caveat).
        </p>
      ) : (
        <div className="table-wrap">
          <table className="container-table">
            <thead>
              <tr>
                <th>Container</th>
                <th>CPU %</th>
                <th>Memory (MB)</th>
              </tr>
            </thead>
            <tbody>
              {summary.containers.map((container) => (
                <tr key={container.name}>
                  <td>{container.name}</td>
                  <td>{container.cpu_percent.toFixed(2)}</td>
                  <td>{container.memory_mb.toFixed(1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function LogEntryRow({ entry }: { entry: LogEntry }) {
  const demo = entry.metadata?.demo === true;
  return (
    <li className={`log-entry level-${entry.level}`}>
      <span className="log-time">
        {new Date(entry.timestamp).toLocaleTimeString()}
      </span>
      <span className={`level-pill ${entry.level}`}>{entry.level}</span>
      <strong className="log-service">{entry.service}</strong>
      <span className="log-message">
        {entry.message}
        {demo && <span className="demo-tag"> demo</span>}
      </span>
      {entry.correlation_id && (
        <span className="muted small log-cid">{entry.correlation_id}</span>
      )}
    </li>
  );
}

function LogsPanel() {
  const [q, setQ] = useState("");
  const [service, setService] = useState("");
  const [level, setLevel] = useState("");
  const [correlationId, setCorrelationId] = useState("");
  const [result, setResult] = useState<LogSearchResult | null>(null);
  const [timeline, setTimeline] = useState<CorrelationTimeline | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const search = useCallback(async () => {
    const token = getToken();
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      setResult(
        await searchLogs(token, {
          q: q.trim() || undefined,
          service: service.trim() || undefined,
          level: level || undefined,
        }),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Log search failed.");
    } finally {
      setBusy(false);
    }
  }, [q, service, level]);

  useEffect(() => {
    void search();
    // Initial load only; filters apply via the Search button.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function loadTimeline(id: string) {
    const token = getToken();
    if (!token || !id.trim()) return;
    setBusy(true);
    setError(null);
    try {
      setTimeline(await fetchCorrelationTimeline(token, id.trim()));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Timeline lookup failed.");
    } finally {
      setBusy(false);
    }
  }

  async function demo() {
    const token = getToken();
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      const scenario = await runDemoScenario(token);
      setCorrelationId(scenario.correlation_id);
      setTimeline(
        await fetchCorrelationTimeline(token, scenario.correlation_id),
      );
      await search();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Demo scenario failed — is OpenSearch running?",
      );
    } finally {
      setBusy(false);
    }
  }

  const unavailable =
    (result && !result.available) || (timeline && !timeline.available);

  return (
    <>
      <p className="muted small">
        Centralised logs from OpenSearch. Search across services, or open one
        correlation ID to see the cross-service timeline. The demo seeds a
        clearly-labelled payment API 504 scenario (metadata.demo=true).
      </p>
      <div className="log-controls">
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Search message text…"
          aria-label="Search message text"
        />
        <input
          value={service}
          onChange={(e) => setService(e.target.value)}
          placeholder="Service (e.g. payment-api)"
          aria-label="Service filter"
        />
        <select
          value={level}
          onChange={(e) => setLevel(e.target.value)}
          aria-label="Level filter"
        >
          <option value="">All levels</option>
          <option value="debug">debug</option>
          <option value="info">info</option>
          <option value="warning">warning</option>
          <option value="error">error</option>
          <option value="critical">critical</option>
        </select>
        <button
          type="button"
          className="ghost"
          onClick={() => void search()}
          disabled={busy}
        >
          Search
        </button>
        <button
          type="button"
          className="primary log-demo"
          onClick={() => void demo()}
          disabled={busy}
        >
          Run payment 504 demo
        </button>
      </div>
      <div className="log-controls">
        <input
          value={correlationId}
          onChange={(e) => setCorrelationId(e.target.value)}
          placeholder="Correlation ID…"
          aria-label="Correlation ID"
          className="log-cid-input"
        />
        <button
          type="button"
          className="ghost"
          onClick={() => void loadTimeline(correlationId)}
          disabled={busy || !correlationId.trim()}
        >
          Open timeline
        </button>
      </div>

      {error && (
        <div className="error banner" role="alert">
          {error}
        </div>
      )}
      {unavailable && (
        <div className="error banner" role="alert">
          Logs unavailable — OpenSearch could not be reached at{" "}
          {(result?.opensearch_url ?? timeline?.opensearch_url) || ""}.{" "}
          {result?.reason ?? timeline?.reason ?? ""} Start the full stack
          with Docker Compose to enable Phase 3 log intelligence; no log
          lines are shown rather than invented ones.
        </div>
      )}

      {timeline?.available && (
        <section aria-label="Correlation timeline">
          <h4>Timeline — {timeline.correlation_id}</h4>
          <p className="muted small">
            {timeline.summary.total_entries} entries · services:{" "}
            {timeline.summary.services.join(" → ") || "none"} ·{" "}
            {timeline.summary.error_count} errors ·{" "}
            {timeline.summary.warning_count} warnings
            {timeline.summary.duration_ms !== null &&
              ` · span ${timeline.summary.duration_ms.toFixed(0)}ms`}
          </p>
          {timeline.entries.length === 0 ? (
            <p className="muted">No log entries found for this correlation ID.</p>
          ) : (
            <ol className="log-list timeline">
              {timeline.entries.map((entry, index) => (
                <LogEntryRow key={`${entry.timestamp}-${index}`} entry={entry} />
              ))}
            </ol>
          )}
        </section>
      )}

      {result?.available && (
        <section aria-label="Log search results">
          <h4>Recent logs</h4>
          {result.entries.length === 0 ? (
            <p className="muted">
              No log entries match yet. Ingest logs via POST /api/logs/ingest
              or run the payment 504 demo.
            </p>
          ) : (
            <ul className="log-list">
              {result.entries.map((entry, index) => (
                <LogEntryRow key={`${entry.timestamp}-${index}`} entry={entry} />
              ))}
            </ul>
          )}
        </section>
      )}
      {!result && !error && <p className="muted">Loading logs…</p>}
    </>
  );
}

function formatMttr(minutes: number | null): string {
  if (minutes === null) return "no resolved incidents yet";
  if (minutes < 60) return `${minutes.toFixed(1)} min`;
  return `${(minutes / 60).toFixed(1)} h`;
}

function DependencyGraph({ graph }: { graph: ServiceGraph | null }) {
  if (!graph) return <p className="muted">Loading service graph…</p>;
  if (graph.edges.length === 0) {
    return (
      <p className="muted">
        No service dependencies mapped yet. Run the payment 504 incident demo
        to seed the demo chain, or add edges via POST
        /api/services/dependencies.
      </p>
    );
  }
  // Simple layered SVG: columns by longest-path depth from a root service.
  const depth = new Map<string, number>();
  const depthOf = (node: string, seen: Set<string>): number => {
    if (depth.has(node)) return depth.get(node) ?? 0;
    if (seen.has(node)) return 0; // cycle guard
    seen.add(node);
    const parents = graph.edges
      .filter((edge) => edge.depends_on === node)
      .map((edge) => edge.service);
    const value =
      parents.length === 0
        ? 0
        : Math.max(...parents.map((parent) => depthOf(parent, seen))) + 1;
    depth.set(node, value);
    return value;
  };
  graph.nodes.forEach((node) => depthOf(node, new Set()));
  const columns = new Map<number, string[]>();
  graph.nodes.forEach((node) => {
    const column = depth.get(node) ?? 0;
    columns.set(column, [...(columns.get(column) ?? []), node]);
  });
  const colWidth = 190;
  const rowHeight = 64;
  const maxRows = Math.max(...[...columns.values()].map((c) => c.length), 1);
  const width = Math.max(columns.size, 1) * colWidth + 20;
  const height = maxRows * rowHeight + 20;
  const position = new Map<string, { x: number; y: number }>();
  columns.forEach((nodes, column) => {
    nodes.forEach((node, row) => {
      position.set(node, {
        x: 10 + column * colWidth,
        y: 10 + row * rowHeight,
      });
    });
  });
  return (
    <>
      <div className="graph-wrap">
        <svg
          className="dep-graph"
          viewBox={`0 0 ${width} ${height}`}
          role="img"
          aria-label="Service dependency graph"
          style={{ minWidth: Math.min(width, 320) }}
        >
          <defs>
            <marker
              id="dep-arrow"
              markerWidth="8"
              markerHeight="8"
              refX="7"
              refY="4"
              orient="auto"
            >
              <path d="M0,0 L8,4 L0,8 z" fill="#2dd4bf" />
            </marker>
          </defs>
          {graph.edges.map((edge) => {
            const from = position.get(edge.service);
            const to = position.get(edge.depends_on);
            if (!from || !to) return null;
            return (
              <line
                key={edge.id}
                x1={from.x + 150}
                y1={from.y + 22}
                x2={to.x - 4}
                y2={to.y + 22}
                stroke="#2dd4bf"
                strokeOpacity="0.55"
                markerEnd="url(#dep-arrow)"
              />
            );
          })}
          {graph.nodes.map((node) => {
            const pos = position.get(node) ?? { x: 10, y: 10 };
            return (
              <g key={node}>
                <rect
                  x={pos.x}
                  y={pos.y}
                  width="150"
                  height="44"
                  rx="10"
                  className="dep-node"
                />
                <text x={pos.x + 75} y={pos.y + 27} className="dep-label">
                  {node}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
      <ul className="dep-list">
        {graph.edges.map((edge) => (
          <li key={edge.id}>
            <strong>{edge.service}</strong>
            <span className="muted"> → depends on </span>
            <strong>{edge.depends_on}</strong>
            <span className="muted"> ({edge.kind})</span>
          </li>
        ))}
      </ul>
    </>
  );
}

function RcaPanel({ incidentId }: { incidentId: number }) {
  const [report, setReport] = useState<RcaReport | null>(null);
  const [useLlm, setUseLlm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const token = getToken();
    if (!token) return;
    fetchIncidentRca(token, incidentId)
      .then((reports) => {
        if (!cancelled && reports.length > 0) setReport(reports[0]);
      })
      .catch(() => {
        // No prior RCA is a normal state, not an error to surface.
      });
    return () => {
      cancelled = true;
    };
  }, [incidentId]);

  async function run() {
    const token = getToken();
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      setReport(await generateIncidentRca(token, incidentId, useLlm));
    } catch (err) {
      setError(err instanceof Error ? err.message : "RCA generation failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="rca-panel" aria-label="Root-cause analysis">
      <h4>Root-cause analysis</h4>
      <p className="muted small">
        Evidence-backed ranking from the correlation timeline, dependency
        graph and monitoring data. The heuristic always runs; Ollama (local
        AI) only adds a clearly labelled narrative when enabled.
      </p>
      <div className="log-controls">
        <button
          type="button"
          className="primary log-demo"
          disabled={busy}
          onClick={() => void run()}
        >
          {busy ? "Analysing…" : report ? "Re-run RCA" : "Run RCA"}
        </button>
        <label className="muted small">
          <input
            type="checkbox"
            checked={useLlm}
            onChange={(e) => setUseLlm(e.target.checked)}
          />{" "}
          Include Ollama AI narrative (if running)
        </label>
      </div>
      {error && (
        <div className="error banner" role="alert">
          {error}
        </div>
      )}
      {report && (
        <div className="rca-report">
          <p>
            <strong>Most likely cause:</strong> {report.most_likely_cause}
          </p>
          <p className="muted small">
            Method: {report.method} · {report.log_entries_considered} log
            entries considered · monitoring{" "}
            {report.monitoring_available ? "available" : "unavailable"} ·
            generated {new Date(report.generated_at).toLocaleString()}
          </p>
          {report.candidates.length > 0 && (
            <ol className="rca-candidates">
              {report.candidates.map((candidate) => (
                <li key={candidate.service}>
                  <strong>{candidate.service}</strong> — score{" "}
                  {candidate.score.toFixed(0)}/100 ({candidate.confidence}{" "}
                  confidence)
                  <ul>
                    {candidate.reasons.map((reason) => (
                      <li key={reason} className="muted small">
                        {reason}
                      </li>
                    ))}
                    {candidate.suggested_checks.map((check) => (
                      <li key={check} className="muted small">
                        Check: {check}
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ol>
          )}
          <details>
            <summary>Evidence ({report.evidence.length})</summary>
            <ul className="rca-evidence">
              {report.evidence.map((item, index) => (
                <li key={`${item.kind}-${index}`} className="muted small">
                  <strong>[{item.kind}]</strong> {item.title} — {item.detail}
                </li>
              ))}
            </ul>
          </details>
          {report.llm.used && report.llm.narrative ? (
            <div className="rca-ai">
              <h5>
                AI narrative (Ollama{report.llm.model ? ` · ${report.llm.model}` : ""})
                — generated text, verify against the evidence above
              </h5>
              <pre className="rca-narrative">{report.llm.narrative}</pre>
            </div>
          ) : (
            <p className="muted small">
              AI narrative: not used ({report.llm.status}
              {report.llm.error ? ` — ${report.llm.error}` : ""}). The
              ranking above is the deterministic heuristic result.
            </p>
          )}
          {report.limitations.length > 0 && (
            <details>
              <summary>Limitations ({report.limitations.length})</summary>
              <ul>
                {report.limitations.map((item) => (
                  <li key={item} className="muted small">
                    {item}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
    </section>
  );
}

function IncidentsPanel({ onChanged }: { onChanged: () => void }) {
  const [incidents, setIncidents] = useState<Incident[] | null>(null);
  const [stats, setStats] = useState<IncidentStats | null>(null);
  const [graph, setGraph] = useState<ServiceGraph | null>(null);
  const [detail, setDetail] = useState<IncidentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [title, setTitle] = useState("");
  const [service, setService] = useState("");
  const [severity, setSeverity] = useState<IncidentSeverity>("high");
  const [owner, setOwner] = useState("");
  const [note, setNote] = useState("");
  const [resolution, setResolution] = useState("");
  const [assignOwner, setAssignOwner] = useState("");

  const load = useCallback(async () => {
    const token = getToken();
    if (!token) return;
    try {
      const [list, statsData, graphData] = await Promise.all([
        fetchIncidents(token),
        fetchIncidentStats(token),
        fetchServiceGraph(token),
      ]);
      setIncidents(list);
      setStats(statsData);
      setGraph(graphData);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load incidents.");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function act(action: () => Promise<IncidentDetail | null>) {
    setBusy(true);
    setError(null);
    try {
      const updated = await action();
      if (updated) setDetail(updated);
      await load();
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Incident action failed.");
    } finally {
      setBusy(false);
    }
  }

  const token = () => getToken() ?? "";

  return (
    <>
      <p className="muted small">
        Incidents with lifecycle timelines, ownership and resolution
        tracking. Create one manually, from a correlation ID or alert via
        the API, or run the labelled payment 504 demo.
      </p>

      {stats && (
        <section className="stat-grid incident-stats" aria-label="Incident stats">
          <article className="stat">
            <span className="stat-value">{stats.by_status.open ?? 0}</span>
            <span className="stat-label">Open</span>
          </article>
          <article className="stat">
            <span className="stat-value">
              {stats.by_status.acknowledged ?? 0}
            </span>
            <span className="stat-label">Acknowledged</span>
          </article>
          <article className="stat">
            <span className="stat-value">{stats.by_status.resolved ?? 0}</span>
            <span className="stat-label">Resolved</span>
          </article>
          <article className="stat">
            <span className="stat-value">{stats.open_critical}</span>
            <span className="stat-label">Open critical</span>
          </article>
          <article className="stat">
            <span className="stat-value stat-mttr">
              {formatMttr(stats.mean_time_to_resolve_minutes)}
            </span>
            <span className="stat-label">Mean time to resolve</span>
          </article>
        </section>
      )}

      <div className="log-controls">
        <button
          type="button"
          className="primary log-demo"
          disabled={busy}
          onClick={() =>
            void act(async () => {
              const demo = await runIncidentDemo(token());
              setNotice(demo.message);
              return demo.incident;
            })
          }
        >
          Create incident from payment 504 demo
        </button>
        <button
          type="button"
          className="ghost"
          disabled={busy}
          onClick={() => void load()}
        >
          Refresh incidents
        </button>
      </div>
      {notice && <p className="muted small">{notice}</p>}
      {error && (
        <div className="error banner" role="alert">
          {error}
        </div>
      )}

      <form
        className="incident-form"
        onSubmit={(event) => {
          event.preventDefault();
          void act(async () => {
            const created = await createIncident(token(), {
              title: title.trim(),
              severity,
              service: service.trim() || undefined,
              owner: owner.trim() || undefined,
            });
            setTitle("");
            setService("");
            setOwner("");
            return created;
          });
        }}
      >
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="New incident title…"
          aria-label="Incident title"
          required
          className="incident-title-input"
        />
        <input
          value={service}
          onChange={(e) => setService(e.target.value)}
          placeholder="Service"
          aria-label="Affected service"
        />
        <select
          value={severity}
          onChange={(e) => setSeverity(e.target.value as IncidentSeverity)}
          aria-label="Severity"
        >
          <option value="critical">critical</option>
          <option value="high">high</option>
          <option value="medium">medium</option>
          <option value="low">low</option>
        </select>
        <input
          value={owner}
          onChange={(e) => setOwner(e.target.value)}
          placeholder="Owner (optional)"
          aria-label="Owner"
        />
        <button type="submit" className="ghost" disabled={busy || !title.trim()}>
          Create incident
        </button>
      </form>

      {incidents === null && !error && (
        <p className="muted">Loading incidents…</p>
      )}
      {incidents !== null && incidents.length === 0 && (
        <p className="muted">
          No incidents yet. Create one above or run the payment 504 demo.
        </p>
      )}
      {incidents !== null && incidents.length > 0 && (
        <ul className="incident-list">
          {incidents.map((incident) => (
            <li key={incident.id}>
              <button
                type="button"
                className={`incident-row${detail?.id === incident.id ? " selected" : ""}`}
                disabled={busy}
                onClick={() =>
                  void act(() => fetchIncident(token(), incident.id))
                }
              >
                <span className={`sev-pill sev-${incident.severity}`}>
                  {incident.severity}
                </span>
                <span className={`status-badge status-${incident.status}`}>
                  {incident.status}
                </span>
                <strong className="incident-row-title">{incident.title}</strong>
                <span className="muted small">
                  {incident.service || "no service"} · {incident.source}
                  {incident.owner ? ` · owner ${incident.owner}` : ""} ·{" "}
                  {new Date(incident.created_at).toLocaleString()}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {detail && (
        <section className="incident-detail" aria-label="Incident detail">
          <h4>
            #{detail.id} {detail.title}
          </h4>
          <p className="muted small">
            {detail.severity} · {detail.status} · source {detail.source}
            {detail.service ? ` · service ${detail.service}` : ""}
            {detail.owner ? ` · owner ${detail.owner}` : " · unassigned"}
            {detail.correlation_id
              ? ` · correlation ${detail.correlation_id}`
              : ""}
          </p>
          {detail.description && <p>{detail.description}</p>}
          {detail.resolution && (
            <p className="muted">Resolution: {detail.resolution}</p>
          )}
          {detail.correlation_id && (
            <p className="muted small">
              {detail.correlation_summary
                ? `Linked logs: ${detail.correlation_summary.total_entries} entries across ${detail.correlation_summary.services.join(" → ")}, ${detail.correlation_summary.error_count} errors.`
                : detail.correlation_available
                  ? "Linked correlation ID has no log entries in OpenSearch."
                  : "Linked log timeline unavailable — OpenSearch could not be reached."}
            </p>
          )}

          <div className="log-controls">
            {detail.status === "open" && (
              <button
                type="button"
                className="ghost"
                disabled={busy}
                onClick={() =>
                  void act(() =>
                    updateIncident(token(), detail.id, {
                      status: "acknowledged",
                    }),
                  )
                }
              >
                Acknowledge
              </button>
            )}
            {detail.status !== "resolved" && (
              <>
                <input
                  value={resolution}
                  onChange={(e) => setResolution(e.target.value)}
                  placeholder="Resolution summary…"
                  aria-label="Resolution summary"
                  className="incident-title-input"
                />
                <button
                  type="button"
                  className="primary log-demo"
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      const updated = await updateIncident(token(), detail.id, {
                        status: "resolved",
                        resolution: resolution.trim() || undefined,
                      });
                      setResolution("");
                      return updated;
                    })
                  }
                >
                  Resolve
                </button>
              </>
            )}
            {detail.status === "resolved" && (
              <button
                type="button"
                className="ghost"
                disabled={busy}
                onClick={() =>
                  void act(() =>
                    updateIncident(token(), detail.id, { status: "open" }),
                  )
                }
              >
                Reopen
              </button>
            )}
            <input
              value={assignOwner}
              onChange={(e) => setAssignOwner(e.target.value)}
              placeholder="Assign owner…"
              aria-label="Assign owner"
            />
            <button
              type="button"
              className="ghost"
              disabled={busy || !assignOwner.trim()}
              onClick={() =>
                void act(async () => {
                  const updated = await updateIncident(token(), detail.id, {
                    owner: assignOwner.trim(),
                  });
                  setAssignOwner("");
                  return updated;
                })
              }
            >
              Assign
            </button>
          </div>

          <RcaPanel key={detail.id} incidentId={detail.id} />

          <h4>Timeline</h4>
          <ol className="log-list timeline">
            {detail.timeline.map((event) => (
              <li key={event.id} className="log-entry">
                <span className="log-time">
                  {new Date(event.created_at).toLocaleString()}
                </span>
                <span className="level-pill info">{event.event_type}</span>
                <span className="log-message">{event.message}</span>
                <span className="muted small">{event.actor}</span>
              </li>
            ))}
          </ol>
          <form
            className="incident-form"
            onSubmit={(event) => {
              event.preventDefault();
              void act(async () => {
                const updated = await addIncidentNote(
                  token(),
                  detail.id,
                  note.trim(),
                );
                setNote("");
                return updated;
              });
            }}
          >
            <input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Add a timeline note…"
              aria-label="Timeline note"
              className="incident-title-input"
            />
            <button
              type="submit"
              className="ghost"
              disabled={busy || !note.trim()}
            >
              Add note
            </button>
          </form>
        </section>
      )}

      <h4>Service dependency map</h4>
      <DependencyGraph graph={graph} />
    </>
  );
}

function Dashboard({
  user,
  onLogout,
}: {
  user: User;
  onLogout: () => void;
}) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [monitoring, setMonitoring] = useState<MonitoringSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    const token = getToken();
    if (!token) return;
    setError(null);
    setRefreshing(true);
    try {
      const [overviewData, monitoringData] = await Promise.all([
        fetchOverview(token),
        fetchMonitoring(token),
      ]);
      setOverview(overviewData);
      setMonitoring(monitoringData);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not load the overview.",
      );
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true" />
          <span className="brand-name">OpsPilot</span>
          <span className="phase-pill">{overview?.phase ?? "Phase 4"}</span>
        </div>
        <div className="topbar-right">
          <span className="user-label">
            {user.full_name || user.email}
          </span>
          <button type="button" className="ghost" onClick={onLogout}>
            Log out
          </button>
        </div>
      </header>

      <main className="content">
        <div className="content-head">
          <h2>Overview</h2>
          <button
            type="button"
            className="ghost"
            onClick={() => void load()}
            disabled={refreshing}
          >
            {refreshing ? "Refreshing…" : "Refresh"}
          </button>
        </div>
        <p className="muted">
          Live monitoring from Prometheus, centralised logs from OpenSearch
          correlated across services by correlation ID, and incidents with
          lifecycle timelines. If a data source is unreachable, its panel
          says so instead of showing invented data.
        </p>

        {error && (
          <div className="error banner" role="alert">
            {error}{" "}
            <button type="button" className="ghost" onClick={() => void load()}>
              Retry
            </button>
          </div>
        )}

        <section className="stat-grid" aria-label="Counts">
          <article className="stat">
            <span className="stat-value">{overview?.services ?? "—"}</span>
            <span className="stat-label">Scrape targets up</span>
          </article>
          <article className="stat">
            <span className="stat-value">{overview?.incidents ?? "—"}</span>
            <span className="stat-label">Open incidents</span>
          </article>
          <article className="stat">
            <span className="stat-value">{overview?.alerts ?? "—"}</span>
            <span className="stat-label">Active alerts</span>
          </article>
        </section>

        <h3>Monitoring</h3>
        <MonitoringPanel summary={monitoring} />

        <h3>Incidents</h3>
        <IncidentsPanel onChanged={() => void load()} />

        <h3>Logs explorer</h3>
        <LogsPanel />

        <h3>Core modules</h3>
        <section className="module-grid">
          {(overview?.modules ?? []).map((mod) => (
            <article key={mod.name} className="module">
              <div className="module-head">
                <h4>{mod.name}</h4>
                <span className="status-pill">Phase {mod.phase}</span>
              </div>
              <p>{mod.function}</p>
              <p className="muted small">Status: {mod.status}</p>
            </article>
          ))}
          {!overview && !error && <p className="muted">Loading modules…</p>}
        </section>
      </main>
    </div>
  );
}

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(true);

  useEffect(() => {
    const token = getToken();
    if (!token) {
      setChecking(false);
      return;
    }
    fetchMe(token)
      .then(setUser)
      .catch(() => setToken(null))
      .finally(() => setChecking(false));
  }, []);

  function logout() {
    setToken(null);
    setUser(null);
  }

  if (checking) {
    return (
      <main className="auth-wrap">
        <p className="muted">Loading OpsPilot…</p>
      </main>
    );
  }
  if (!user) return <AuthScreen onAuthed={setUser} />;
  return <Dashboard user={user} onLogout={logout} />;
}
