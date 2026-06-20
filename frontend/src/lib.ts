"use client";
// rest of the file stays exactly the same...
// =============================================================
// CLIENT LIBRARY - Strongly-typed API client + Auth + State
// Fix 10 foundation: All API calls now have proper TypeScript types
// =============================================================

import axios, { AxiosError, AxiosInstance } from "axios";
import { create } from "zustand";
import { persist } from "zustand/middleware";

// =============================================================
// CONFIG
// =============================================================

const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
if (process.env.NODE_ENV === "production" && API_URL.includes("localhost")) {
  console.error(
    "⚠️  [CONFIG ERROR] NEXT_PUBLIC_API_URL is using 'localhost' in production! " +
    "Set it to your real API URL (e.g., https://api.example.com). " +
    "Current value: " + API_URL
  );
}const KEYCLOAK_URL = process.env.NEXT_PUBLIC_KEYCLOAK_URL || "http://localhost:8080";
const KEYCLOAK_REALM = process.env.NEXT_PUBLIC_KEYCLOAK_REALM || "iac-drift";
const KEYCLOAK_CLIENT_ID = process.env.NEXT_PUBLIC_KEYCLOAK_CLIENT_ID || "iac-drift-frontend";

// =============================================================
// TYPE DEFINITIONS (Replace with generated types when ready)
// =============================================================

export type Severity = "security" | "functional" | "cosmetic" | "critical" | "high" | "medium" | "low";
export type CloudProviderType = "aws" | "gcp" | "azure" | "localstack";
export type DriftSeverity = "security" | "functional" | "cosmetic";
export type ScanStatus = "pending" | "running" | "completed" | "failed";
export type ComplianceStatus = "pass" | "fail" | "manual_review" | "not_applicable";
export type ApprovalStatus = "pending" | "approved" | "rejected" | "changes_requested";
export type UserRole = "admin" | "operator" | "viewer" | "auditor";

export interface User {
  id: string;
  username: string;
  email: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  last_login: string | null;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface CloudAccount {
  id: string;
  provider: CloudProviderType;
  account_id: string;
  alias: string | null;
  regions: string[];
  is_active: boolean;
  last_scan_at: string | null;
  created_at: string;
}

export interface Scan {
  id: string;
  cloud_account_id: string;
  provider: CloudProviderType;
  status: ScanStatus;
  scan_type: string;
  regions: string[];
  resource_count: number;
  started_at: string | null;
  completed_at: string | null;
  error_message: string | null;
  initiator: string | null;
  created_at: string;
}

export interface Resource {
  id: string;
  scan_id: string;
  cloud_account_id: string;
  provider: CloudProviderType;
  resource_type: string;
  external_id: string;
  name: string;
  region: string | null;
  attributes: Record<string, unknown>;
  tags: Record<string, string>;
  monthly_cost: number | null;
  created_at: string;
}

export interface TopologyNode {
  id: string;
  label: string;
  type: string;
  provider: CloudProviderType;
  drift_status: "in_sync" | "cosmetic" | "functional" | "security";
  compliance_violations: number;
  monthly_cost: number | null;
}

export interface TopologyEdge {
  source: string;
  target: string;
  relationship: string;
  edge_type: "explicit" | "implicit" | "sg_ref" | "data_source";
}

export interface TopologyResponse {
  nodes: TopologyNode[];
  edges: TopologyEdge[];
  summary: {
    total_resources: number;
    total_relationships: number;
    providers: Record<string, number>;
    total_monthly_cost: number;
    drift_count: number;
    violation_count: number;
  };
}

export interface DriftEvent {
  id: string;
  resource_id: string;
  scan_id: string;
  severity: DriftSeverity;
  attribute_name: string;
  declared_value: unknown;
  actual_value: unknown;
  semantic_equivalent: boolean;
  cascade_affected: string[];
  root_cause: string | null;
  detected_at: string;
  remediated: boolean;
}

export interface DriftSummary {
  total_events: number;
  by_severity: Record<string, number>;
  by_provider: Record<string, number>;
  recent_events: DriftEvent[];
}

export interface ComplianceScan {
  id: string;
  cloud_account_id: string;
  provider: CloudProviderType;
  framework: string;
  status: ScanStatus;
  pass_count: number;
  fail_count: number;
  manual_count: number;
  score: number;
  started_at: string | null;
  completed_at: string | null;
}

export interface ComplianceFinding {
  id: string;
  control_id: string;
  control_title: string;
  severity: string;
  status: ComplianceStatus;
  evidence: Record<string, unknown>;
  remediation_guidance: string | null;
  created_at: string;
}

export interface ComplianceSummary {
  overall_score: number;
  by_provider: Record<string, number>;
  by_framework: Record<string, number>;
  trend: Array<{ date: string; score: number }>;
  critical_findings: ComplianceFinding[];
}

export interface Policy {
  id: string;
  name: string;
  description: string | null;
  provider: CloudProviderType | null;
  severity: string;
  enabled: boolean;
  version: number;
  author: string | null;
  rego_content: string;
  created_at: string;
  updated_at: string;
}

export interface PolicyTestRequest {
  rego_content: string;
  input_data: Record<string, unknown>;
}

export interface PolicyTestResponse {
  violations: string[];
  valid: boolean;
  errors: string[];
}

export interface AffectedResource {
  resource_id: string;
  resource_name: string;
  resource_type: string;
  disruption_probability: number;
  severity: "low" | "medium" | "high" | "critical";
  distance: number;
  direct_impact: boolean;
}

export interface BlastRadiusResponse {
  plan_id: string;
  affected_resources: AffectedResource[];
  graph_size: number;
  model_version: string;
  confidence: number;
  summary: string | null;
  cost_impact: Record<string, unknown> | null;
  compliance_impact: Record<string, unknown> | null;
  created_at: string;
}

export interface CostEstimate {
  id: string;
  current_monthly: number;
  projected_monthly: number;
  monthly_delta: number;
  breakdown: Record<string, number>;
  currency: string;
  source: string;
  created_at: string;
}

export interface CostSummary {
  current_monthly: number;
  projected_monthly: number;
  delta: number;
  by_provider: Record<string, number>;
  by_service: Record<string, number>;
  trend: Array<Record<string, unknown>>;
}

export interface LLMSummary {
  summary: string;
  risk_assessment: string;
  recommendations: string[];
  model_used: string;
}

export interface LLMQueryResponse {
  answer: string;
  sources: string[];
}

export interface ApprovalComment {
  id: string;
  approval_id: string;
  user: string;
  comment: string;
  created_at: string;
}

export interface CostEstimateSummary {
  current_monthly: number;
  projected_monthly: number;
  monthly_delta: number;
  currency: string;
}

export interface BlastRadiusSummary {
  graph_size: number;
  affected_count: number;
  confidence: number;
  summary: string | null;
}

export interface Approval {
  id: string;
  plan_id: string;
  title: string;
  description: string | null;
  status: ApprovalStatus;
  requested_by: string;
  reviewed_by: string | null;
  review_comments: string | null;
  decision_at: string | null;
  created_at: string;
  updated_at: string;
  comments: ApprovalComment[];
  // Optional nested fields from /approvals/{id} full context
  cost_estimate?: CostEstimateSummary;
  blast_radius?: BlastRadiusSummary;
  llm_summary?: string;
}


export interface TimelineSnapshot {
  id: string;
  cloud_account_id: string;
  scan_id: string | null;
  resource_count: number;
  valid_from: string;
  valid_to: string | null;
  changed_by: string | null;
  change_reason: string | null;
}

export interface TimelineDiff {
  id: string;
  snapshot_from_id: string;
  snapshot_to_id: string;
  diff_data: {
    summary: { added: number; removed: number; modified: number };
    added: Array<Record<string, unknown>>;
    removed: Array<Record<string, unknown>>;
    modified: Array<{ external_id: string; name: string; changes: Record<string, { old: unknown; new: unknown }> }>;
  };
  resources_added: number;
  resources_modified: number;
  resources_removed: number;
  created_at: string;
}

export interface NLToIaCResponse {
  id: string;
  structured_spec: Record<string, unknown>;
  terraform_hcl: string | null;
  pulumi_typescript: string | null;
  validation_report: {
    valid: boolean;
    resource_count: number;
    warnings: string[];
    provider: string;
  };
  warnings: string[];
  created_at: string;
}

// =============================================================
// AXIOS INSTANCE (Strongly-typed)
// =============================================================

class ApiError extends Error {
  status: number;
  detail: string;
  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

class ApiClient {
  private client: AxiosInstance;
  private getToken: () => string | null = () => null;

  constructor(baseURL: string) {
    this.client = axios.create({
      baseURL,
      timeout: 180000,
      headers: { "Content-Type": "application/json" },
    });

    this.client.interceptors.request.use((config) => {
      const token = this.getToken();
      if (token && config.headers) {
        config.headers.Authorization = `Bearer ${token}`;
      }
      if (config.headers) {
        config.headers["X-Correlation-ID"] = crypto.randomUUID();
      }
      return config;
    });

    this.client.interceptors.response.use(
      (response) => response,
      (error: AxiosError<{ detail?: string }>) => {
        if (error.response?.status === 401 && typeof window !== "undefined") {
          window.location.href = "/login";
        }
        const status = error.response?.status || 500;
        const detail = error.response?.data?.detail || error.message || "Unknown error";
        return Promise.reject(new ApiError(status, detail));
      }
    );
  }

  setTokenProvider(fn: () => string | null) {
    this.getToken = fn;
  }

  // Typed HTTP methods
  get<T = unknown>(url: string, config?: { params?: Record<string, unknown> }): Promise<{ data: T }> {
    return this.client.get<T>(url, config);
  }

  post<T = unknown>(url: string, data?: unknown, config?: { params?: Record<string, unknown> }): Promise<{ data: T }> {
    return this.client.post<T>(url, data, config);
  }

  put<T = unknown>(url: string, data?: unknown, config?: { params?: Record<string, unknown> }): Promise<{ data: T }> {
    return this.client.put<T>(url, data, config);
  }

  delete<T = unknown>(url: string, config?: { params?: Record<string, unknown> }): Promise<{ data: T }> {
    return this.client.delete<T>(url, config);
  }

  patch<T = unknown>(url: string, data?: unknown, config?: { params?: Record<string, unknown> }): Promise<{ data: T }> {
    return this.client.patch<T>(url, data, config);
  }
}

export const api = new ApiClient(API_URL);
export { ApiError };

// =============================================================
// AUTH STORE (Zustand with persistence)
// =============================================================

interface AuthState {
  user: User | null;
  token: string | null;
  isAuthenticated: boolean;
  login: (token: string, user: User) => void;
  logout: () => void;
  setUser: (user: User) => void;
}

export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      user: null,
      token: null,
      isAuthenticated: false,
      login: (token, user) => {
        if (typeof window !== "undefined") {
          localStorage.setItem("auth_token", token);
        }
        set({ token, user, isAuthenticated: true });
      },
      logout: () => {
        if (typeof window !== "undefined") {
          localStorage.removeItem("auth_token");
        }
        set({ token: null, user: null, isAuthenticated: false });
      },
      setUser: (user) => set({ user }),
    }),
    { name: "iac-auth" }
  )
);

if (typeof window !== "undefined") {
  api.setTokenProvider(() => localStorage.getItem("auth_token") || useAuthStore.getState().token);
}

// =============================================================
// OIDC / Keycloak integration
// =============================================================

export const keycloakConfig = {
  url: KEYCLOAK_URL,
  realm: KEYCLOAK_REALM,
  clientId: KEYCLOAK_CLIENT_ID,
};

export async function loginWithKeycloak(): Promise<void> {
  if (typeof window === "undefined") return;
  const redirectUri = encodeURIComponent(window.location.origin + "/login");
  const authUrl = `${KEYCLOAK_URL}/realms/${KEYCLOAK_REALM}/protocol/openid-connect/auth?client_id=${KEYCLOAK_CLIENT_ID}&redirect_uri=${redirectUri}&response_type=code&scope=openid+profile+email`;
  window.location.href = authUrl;
}

export async function exchangeCodeForToken(code: string): Promise<{ access_token: string; user: User }> {
  const tokenUrl = `${KEYCLOAK_URL}/realms/${KEYCLOAK_REALM}/protocol/openid-connect/token`;
  const params = new URLSearchParams({
    grant_type: "authorization_code",
    client_id: KEYCLOAK_CLIENT_ID,
    code,
    redirect_uri: window.location.origin + "/login",
  });
  const response = await axios.post(tokenUrl, params, {
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
  });
  const userInfoResponse = await axios.get(
    `${KEYCLOAK_URL}/realms/${KEYCLOAK_REALM}/protocol/openid-connect/userinfo`,
    { headers: { Authorization: `Bearer ${response.data.access_token}` } }
  );
  return {
    access_token: response.data.access_token,
    user: {
      id: userInfoResponse.data.sub,
      username: userInfoResponse.data.preferred_username,
      email: userInfoResponse.data.email,
      role: "viewer",
      is_active: true,
      created_at: new Date().toISOString(),
      last_login: new Date().toISOString(),
    },
  };
}

// =============================================================
// LOGIN (typed)
// =============================================================

export async function loginLocal(username: string, password: string): Promise<TokenResponse> {
  const r = await api.post<TokenResponse>("/api/v1/auth/login", { username, password });
  return r.data;
}

// =============================================================
// TYPED API HELPERS (Fix 10 — replaces all `any`)
// =============================================================

// Auth
export const authApi = {
  login: (username: string, password: string) => api.post<TokenResponse>("/api/v1/auth/login", { username, password }),
  me: () => api.get<User>("/api/v1/auth/me"),
};

// Cloud Accounts
export const cloudAccountApi = {
  list: () => api.get<CloudAccount[]>("/api/v1/infrastructure/cloud-accounts"),
  create: (data: { provider: CloudProviderType; account_id: string; alias?: string; regions?: string[] }) =>
    api.post<CloudAccount>("/api/v1/infrastructure/cloud-accounts", data),
};

// Scans
export const scanApi = {
  list: (params?: { provider?: string; status?: string; limit?: number }) =>
    api.get<Scan[]>("/api/v1/infrastructure/scans", { params }),
  get: (id: string) => api.get<Scan>(`/api/v1/infrastructure/scans/${id}`),
  trigger: (data: { provider: CloudProviderType; account_ids?: string[]; regions?: string[]; scan_type?: string }) =>
    api.post<Scan>("/api/v1/infrastructure/scans", data),
  resources: (params?: { provider?: string; limit?: number }) =>
    api.get<Resource[]>("/api/v1/infrastructure/resources", { params }),
  topology: (cloud_account_id?: string) =>
    api.get<TopologyResponse>("/api/v1/infrastructure/topology", {
      params: cloud_account_id ? { cloud_account_id } : undefined,
    }),
  timeline: (cloud_account_id?: string) =>
    api.get<TimelineSnapshot[]>("/api/v1/infrastructure/timeline", {
      params: cloud_account_id ? { cloud_account_id } : undefined,
    }),
  timelineDiff: (snapshot_id: string) =>
    api.get<TimelineDiff>(`/api/v1/infrastructure/timeline/${snapshot_id}/diff`),
};

// Drift
export const driftApi = {
  list: (params?: { severity?: string; remediated?: boolean; limit?: number }) =>
    api.get<DriftEvent[]>("/api/v1/drift/events", { params }),
  summary: () => api.get<DriftSummary>("/api/v1/drift/summary"),
  detect: (background: boolean = true) =>
    api.post<{ status: string; events_created?: number }>("/api/v1/drift/detect", null, { params: { background: String(background) } }),
};

// Compliance
export const complianceApi = {
  listScans: (provider?: string) =>
    api.get<ComplianceScan[]>("/api/v1/compliance/scans", { params: provider ? { provider } : undefined }),
  triggerScan: (cloud_account_id: string) =>
    api.post<ComplianceScan>(`/api/v1/compliance/scans?cloud_account_id=${cloud_account_id}`),
  summary: () => api.get<ComplianceSummary>("/api/v1/compliance/summary"),
  findings: (params?: { scan_id?: string; severity?: string; status?: string; limit?: number }) =>
    api.get<ComplianceFinding[]>("/api/v1/compliance/findings", { params }),
};

// Policies
export const policyApi = {
  list: () => api.get<Policy[]>("/api/v1/policies"),
  get: (id: string) => api.get<Policy>(`/api/v1/policies/${id}`),
  create: (data: { name: string; description?: string; provider?: string; severity?: string; rego_content: string }) =>
    api.post<Policy>("/api/v1/policies", data),
  update: (id: string, data: Partial<{ description: string; severity: string; rego_content: string; enabled: boolean }>) =>
    api.put<Policy>(`/api/v1/policies/${id}`, data),
  delete: (id: string) => api.delete<void>(`/api/v1/policies/${id}`),
  test: (data: PolicyTestRequest) => api.post<PolicyTestResponse>("/api/v1/policies/test", data),
};

// Analysis
export const analysisApi = {
  blastRadius: (data: { plan_json: Record<string, unknown>; include_cost?: boolean; include_compliance?: boolean }) =>
    api.post<BlastRadiusResponse>("/api/v1/analysis/blast-radius", data),
  costEstimate: (data: { plan_json?: Record<string, unknown>; resource_id?: string }) =>
    api.post<CostEstimate>("/api/v1/analysis/cost/estimate", data),
  costSummary: () => api.get<CostSummary>("/api/v1/analysis/cost/summary"),
  llmSummary: (data: { plan_json: Record<string, unknown>; context?: string }) =>
    api.post<LLMSummary>("/api/v1/analysis/llm/summary", data),
  llmQuery: (data: { question: string; context_resource_ids?: string[] }) =>
    api.post<LLMQueryResponse>("/api/v1/analysis/llm/query", data),
};

// Approvals
export const approvalApi = {
  list: (status?: string) =>
    api.get<Approval[]>("/api/v1/analysis/approvals", { params: status ? { status } : undefined }),
  get: (id: string) => api.get<Approval>(`/api/v1/analysis/approvals/${id}`),
  create: (data: { plan_id: string; title: string; description?: string; plan_data: Record<string, unknown> }) =>
    api.post<Approval>("/api/v1/analysis/approvals", data),
  review: (id: string, data: { status: "approved" | "rejected" | "changes_requested"; comments?: string }) =>
    api.post<Approval>(`/api/v1/analysis/approvals/${id}/review`, data),
  addComment: (id: string, data: { comment: string }) =>
    api.post<{ id: string; user: string; comment: string; created_at: string }>(`/api/v1/analysis/approvals/${id}/comments`, data),
};

// NL to IaC
export const nlToIaCApi = {
  generate: (data: { description: string; provider?: CloudProviderType }) =>
    api.post<NLToIaCResponse>("/api/v1/nl-to-iac", data),
};

// =============================================================
// UI STATE STORE (Zustand)
// =============================================================

interface UiState {
  sidebarCollapsed: boolean;
  toggleSidebar: () => void;
  activeProvider: "all" | CloudProviderType;
  setActiveProvider: (p: UiState["activeProvider"]) => void;
  selectedAccountId: string | null;
  setSelectedAccountId: (id: string | null) => void;
}

export const useUiStore = create<UiState>()(
  persist(
    (set) => ({
      sidebarCollapsed: false,
      toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
      activeProvider: "all",
      setActiveProvider: (p) => set({ activeProvider: p }),
      selectedAccountId: null,
      setSelectedAccountId: (id) => set({ selectedAccountId: id }),
    }),
    { name: "iac-ui" }
  )
);

// =============================================================
// RBAC HELPERS
// =============================================================

export const ROLE_HIERARCHY: Record<UserRole, number> = {
  auditor: 1,
  viewer: 2,
  operator: 3,
  admin: 4,
};

export function hasRole(role: UserRole, requiredRole: UserRole): boolean {
  return (ROLE_HIERARCHY[role] || 0) >= (ROLE_HIERARCHY[requiredRole] || 99);
}

export function canApprove(role: UserRole): boolean {
  return hasRole(role, "operator");
}

export function canScan(role: UserRole): boolean {
  return hasRole(role, "operator");
}

export function canAuthorPolicies(role: UserRole): boolean {
  return hasRole(role, "admin");
}

// =============================================================
// FORMAT HELPERS
// =============================================================

export function formatCurrency(value: number, currency = "USD"): string {
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency,
    minimumFractionDigits: 0,
    maximumFractionDigits: 0,
  }).format(value);
}

export function formatNumber(value: number): string {
  return new Intl.NumberFormat("en-US").format(value);
}

export function formatDate(date: string | Date): string {
  return new Date(date).toLocaleString();
}

export function formatRelativeTime(date: string | Date): string {
  const ms = Date.now() - new Date(date).getTime();
  const seconds = Math.floor(ms / 1000);
  if (seconds < 60) return `${seconds}s ago`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  return `${days}d ago`;
}

export function truncate(str: string, maxLen = 50): string {
  if (!str) return "";
  return str.length > maxLen ? str.substring(0, maxLen) + "..." : str;
}

// =============================================================
// SEVERITY HELPERS
// =============================================================

export const SEVERITY_COLORS: Record<Severity, string> = {
  security: "#ef4444",
  functional: "#f97316",
  cosmetic: "#f59e0b",
  critical: "#dc2626",
  high: "#ea580c",
  medium: "#ca8a04",
  low: "#65a30d",
};

export function getSeverityColor(severity: string): string {
  return SEVERITY_COLORS[severity as Severity] || "#64748b";
}
