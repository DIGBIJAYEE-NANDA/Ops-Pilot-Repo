const API_URL: string =
  import.meta.env.VITE_API_URL ?? "http://localhost:8000";

export interface User {
  id: number;
  email: string;
  full_name: string;
  is_active: boolean;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: User;
}

export interface ModuleStatus {
  name: string;
  function: string;
  phase: number;
  status: string;
}

export interface Overview {
  services: number;
  incidents: number;
  alerts: number;
  phase: string;
  modules: ModuleStatus[];
}

export interface HostMetrics {
  cpu_percent: number | null;
  memory_percent: number | null;
  disk_percent: number | null;
}

export interface TargetStatus {
  job: string;
  instance: string;
  health: string;
  last_error: string;
}

export interface ContainerMetric {
  name: string;
  cpu_percent: number;
  memory_mb: number;
}

export interface MonitoringAlert {
  name: string;
  severity: string;
  message: string;
  value: number | null;
  threshold: number | null;
}

export interface MonitoringSummary {
  available: boolean;
  reason: string | null;
  prometheus_url: string;
  checked_at: string;
  host: HostMetrics;
  targets: TargetStatus[];
  containers: ContainerMetric[];
  alerts: MonitoringAlert[];
  thresholds: {
    cpu_percent: number;
    memory_percent: number;
    disk_percent: number;
  };
}

const TOKEN_KEY = "opspilot_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null): void {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init.headers ?? {}) },
    });
  } catch {
    throw new Error(
      `Could not reach the OpsPilot API at ${API_URL}. Is the backend running?`,
    );
  }
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
      else if (Array.isArray(body.detail) && body.detail.length > 0) {
        const first = body.detail[0] as { msg?: string };
        if (first.msg) detail = first.msg;
      }
    } catch {
      // Keep the generic message.
    }
    throw new Error(detail);
  }
  return (await response.json()) as T;
}

export function register(
  email: string,
  password: string,
  fullName: string,
): Promise<TokenResponse> {
  return request<TokenResponse>("/api/auth/register", {
    method: "POST",
    body: JSON.stringify({ email, password, full_name: fullName }),
  });
}

export function login(email: string, password: string): Promise<TokenResponse> {
  return request<TokenResponse>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export function fetchMe(token: string): Promise<User> {
  return request<User>("/api/auth/me", {
    headers: { Authorization: `Bearer ${token}` },
  });
}

export function fetchOverview(token: string): Promise<Overview> {
  return request<Overview>("/api/overview", {
    headers: { Authorization: `Bearer ${token}` },
  });
}

export function fetchMonitoring(token: string): Promise<MonitoringSummary> {
  return request<MonitoringSummary>("/api/monitoring/summary", {
    headers: { Authorization: `Bearer ${token}` },
  });
}
