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

export interface DatabaseMetrics {
  available: boolean;
  up: boolean | null;
  active_connections: number | null;
  max_connections: number | null;
  database_size_bytes: number | null;
  transactions_per_second: number | null;
  cache_hit_ratio_percent: number | null;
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
  database: DatabaseMetrics;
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

// --- Phase 3 log intelligence ----------------------------------------------

export interface LogEntry {
  timestamp: string;
  service: string;
  level: string;
  message: string;
  correlation_id: string | null;
  metadata: Record<string, unknown>;
}

export interface LogSearchResult {
  available: boolean;
  reason: string | null;
  opensearch_url: string;
  entries: LogEntry[];
}

export interface CorrelationTimeline {
  available: boolean;
  reason: string | null;
  opensearch_url: string;
  correlation_id: string;
  entries: LogEntry[];
  summary: {
    correlation_id: string;
    total_entries: number;
    services: string[];
    error_count: number;
    warning_count: number;
    first_timestamp: string | null;
    last_timestamp: string | null;
    duration_ms: number | null;
  };
}

export interface DemoScenario {
  scenario: string;
  correlation_id: string;
  entries_indexed: number;
  message: string;
}

export interface LogSearchFilters {
  q?: string;
  service?: string;
  level?: string;
  correlationId?: string;
}

export function searchLogs(
  token: string,
  filters: LogSearchFilters,
): Promise<LogSearchResult> {
  const params = new URLSearchParams();
  if (filters.q) params.set("q", filters.q);
  if (filters.service) params.set("service", filters.service);
  if (filters.level) params.set("level", filters.level);
  if (filters.correlationId)
    params.set("correlation_id", filters.correlationId);
  const query = params.toString();
  return request<LogSearchResult>(
    `/api/logs/search${query ? `?${query}` : ""}`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
}

export function fetchCorrelationTimeline(
  token: string,
  correlationId: string,
): Promise<CorrelationTimeline> {
  return request<CorrelationTimeline>(
    `/api/logs/correlation/${encodeURIComponent(correlationId)}`,
    { headers: { Authorization: `Bearer ${token}` } },
  );
}

export function runDemoScenario(token: string): Promise<DemoScenario> {
  return request<DemoScenario>("/api/logs/demo-scenario", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
}

// --- Phase 4 incident management -------------------------------------------

export type IncidentSeverity = "critical" | "high" | "medium" | "low";
export type IncidentStatus = "open" | "acknowledged" | "resolved";

export interface Incident {
  id: number;
  title: string;
  description: string;
  severity: IncidentSeverity;
  status: IncidentStatus;
  source: string;
  service: string;
  correlation_id: string | null;
  owner: string | null;
  created_by: string;
  created_at: string;
  acknowledged_at: string | null;
  resolved_at: string | null;
  resolution: string | null;
}

export interface IncidentEvent {
  id: number;
  event_type: string;
  message: string;
  actor: string;
  created_at: string;
}

export interface IncidentDetail extends Incident {
  timeline: IncidentEvent[];
  correlation_summary: CorrelationTimeline["summary"] | null;
  correlation_available: boolean;
}

export interface IncidentStats {
  by_status: Record<string, number>;
  by_severity: Record<string, number>;
  open_critical: number;
  resolved_count: number;
  mean_time_to_resolve_minutes: number | null;
}

export interface ServiceDependency {
  id: number;
  service: string;
  depends_on: string;
  kind: string;
  created_at: string;
}

export interface ServiceGraph {
  nodes: string[];
  edges: ServiceDependency[];
}

export interface IncidentDemo {
  incident: IncidentDetail;
  correlation_id: string | null;
  logs_seeded: boolean;
  dependencies_seeded: string[];
  message: string;
}

function authHeaders(token: string): Record<string, string> {
  return { Authorization: `Bearer ${token}` };
}

export function fetchIncidents(token: string): Promise<Incident[]> {
  return request<Incident[]>("/api/incidents?limit=50", {
    headers: authHeaders(token),
  });
}

export function fetchIncidentStats(token: string): Promise<IncidentStats> {
  return request<IncidentStats>("/api/incidents/stats", {
    headers: authHeaders(token),
  });
}

export function fetchIncident(
  token: string,
  id: number,
): Promise<IncidentDetail> {
  return request<IncidentDetail>(`/api/incidents/${id}`, {
    headers: authHeaders(token),
  });
}

export interface IncidentCreate {
  title: string;
  description?: string;
  severity: IncidentSeverity;
  service?: string;
  owner?: string;
}

export function createIncident(
  token: string,
  payload: IncidentCreate,
): Promise<IncidentDetail> {
  return request<IncidentDetail>("/api/incidents", {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export interface IncidentUpdate {
  status?: IncidentStatus;
  severity?: IncidentSeverity;
  owner?: string | null;
  resolution?: string;
}

export function updateIncident(
  token: string,
  id: number,
  payload: IncidentUpdate,
): Promise<IncidentDetail> {
  return request<IncidentDetail>(`/api/incidents/${id}`, {
    method: "PATCH",
    headers: authHeaders(token),
    body: JSON.stringify(payload),
  });
}

export function addIncidentNote(
  token: string,
  id: number,
  message: string,
): Promise<IncidentDetail> {
  return request<IncidentDetail>(`/api/incidents/${id}/notes`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ message }),
  });
}

export function runIncidentDemo(token: string): Promise<IncidentDemo> {
  return request<IncidentDemo>("/api/incidents/demo", {
    method: "POST",
    headers: authHeaders(token),
  });
}

export function fetchServiceGraph(token: string): Promise<ServiceGraph> {
  return request<ServiceGraph>("/api/services/graph", {
    headers: authHeaders(token),
  });
}

// --- Phase 5 AI RCA ---------------------------------------------------------

export interface RcaEvidenceItem {
  kind: string;
  title: string;
  detail: string;
  service: string | null;
  timestamp: string | null;
}

export interface RcaCandidate {
  service: string;
  score: number;
  confidence: string;
  reasons: string[];
  suggested_checks: string[];
}

export interface RcaReport {
  id: number | null;
  incident_id: number | null;
  correlation_id: string | null;
  generated_at: string;
  method: string; // "heuristic" | "heuristic+ollama"
  summary: string;
  most_likely_cause: string;
  candidates: RcaCandidate[];
  evidence: RcaEvidenceItem[];
  logs_available: boolean;
  log_entries_considered: number;
  monitoring_available: boolean;
  llm: {
    enabled: boolean;
    used: boolean;
    model: string | null;
    status: string;
    narrative: string | null;
    error: string | null;
  };
  limitations: string[];
}

export function generateIncidentRca(
  token: string,
  incidentId: number,
  useLlm: boolean | null,
): Promise<RcaReport> {
  return request<RcaReport>(`/api/incidents/${incidentId}/rca`, {
    method: "POST",
    headers: authHeaders(token),
    body: JSON.stringify({ use_llm: useLlm }),
  });
}

export function fetchIncidentRca(
  token: string,
  incidentId: number,
): Promise<RcaReport[]> {
  return request<RcaReport[]>(`/api/incidents/${incidentId}/rca`, {
    headers: authHeaders(token),
  });
}
