import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  MonitoringSummary,
  Overview,
  User,
  fetchMe,
  fetchMonitoring,
  fetchOverview,
  getToken,
  login,
  register,
  setToken,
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
          <span className="phase-pill">{overview?.phase ?? "Phase 2"}</span>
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
          Live monitoring from Prometheus: host metrics from node-exporter,
          container metrics from cAdvisor, and threshold alerts evaluated by
          OpsPilot. If Prometheus is unreachable, the panel below says so
          instead of showing invented numbers.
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
