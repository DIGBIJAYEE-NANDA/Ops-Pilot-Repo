import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  Overview,
  User,
  fetchMe,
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

function Dashboard({
  user,
  onLogout,
}: {
  user: User;
  onLogout: () => void;
}) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    const token = getToken();
    if (!token) return;
    setError(null);
    try {
      setOverview(await fetchOverview(token));
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Could not load the overview.",
      );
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
          <span className="phase-pill">{overview?.phase ?? "Phase 1"}</span>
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
        <h2>Overview</h2>
        <p className="muted">
          No collectors are connected yet — monitoring arrives in Phase 2
          (Prometheus). These counts are a genuine empty state, not sample
          data.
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
            <span className="stat-label">Services monitored</span>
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
