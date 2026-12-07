// ------------------------------------------
// FlowOps API client
// ------------------------------------------

const DEFAULT_API_BASE_URL = "http://localhost:8000/api/v1";

export const API_BASE_URL = (
  (import.meta.env.VITE_API_BASE_URL as string | undefined)?.trim() ||
  DEFAULT_API_BASE_URL
).replace(/\/+$/, "");

const TOKEN_STORAGE_KEY = "flowops_access_token";

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // Ignore storage quota or private-mode errors
  }
}

export function clearStoredToken(): void {
  try {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
}

// ------------------------------------------
// Types matching backend/app/schemas.py
// ------------------------------------------

export interface UserRead {
  id: number;
  email: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
}

export interface SerializedNode {
  id: string;
  type: "workflow";
  position: { x: number; y: number };
  data: {
    label: string;
    kind: string;
  };
}

export interface SerializedEdge {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
  type?: string;
}

export interface WorkflowDefinition {
  nodes?: SerializedNode[];
  edges?: SerializedEdge[];
}

export interface WorkflowRead {
  id: number;
  name: string;
  description: string | null;
  definition: WorkflowDefinition;
  is_active: boolean;
  created_at: string;
  updated_at: string | null;
}

export interface WorkflowCreate {
  name: string;
  description?: string | null;
  definition: WorkflowDefinition;
}

export interface WorkflowUpdate {
  name?: string;
  description?: string | null;
  definition?: WorkflowDefinition;
  is_active?: boolean;
}

// ------------------------------------------
// Error handling
// ------------------------------------------

export class ApiError extends Error {
  status: number;
  isUnauthorized: boolean;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.isUnauthorized = status === 401;
  }
}

async function parseErrorMessage(response: Response): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") {
      return body.detail;
    }
    if (Array.isArray(body?.detail) && body.detail.length > 0) {
      const first = body.detail[0];
      if (typeof first?.msg === "string") {
        const field = Array.isArray(first.loc)
          ? String(first.loc[first.loc.length - 1])
          : "";
        return field ? `${field}: ${first.msg}` : first.msg;
      }
    }
  } catch {
    // Response body wasn't JSON
  }

  return `Request failed (${response.status})`;
}

async function request<T>(
  path: string,
  options: RequestInit & { token?: string | null } = {}
): Promise<T> {
  const { token, headers, ...rest } = options;

  const mergedHeaders = new Headers(headers);
  if (token) {
    mergedHeaders.set("Authorization", `Bearer ${token}`);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...rest,
      headers: mergedHeaders,
    });
  } catch {
    throw new ApiError(
      "Could not reach the FlowOps API server. Make sure the backend is running.",
      0
    );
  }

  if (!response.ok) {
    const message = await parseErrorMessage(response);
    throw new ApiError(message, response.status);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

// ------------------------------------------
// Auth endpoints
// ------------------------------------------

export function registerUser(
  email: string,
  password: string
): Promise<UserRead> {
  return request<UserRead>("/auth/register", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
}

export function loginUser(
  email: string,
  password: string
): Promise<TokenResponse> {
  const form = new URLSearchParams();
  form.set("username", email);
  form.set("password", password);

  return request<TokenResponse>("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: form.toString(),
  });
}

export function getCurrentUser(token: string): Promise<UserRead> {
  return request<UserRead>("/auth/me", {
    method: "GET",
    token,
  });
}

// ------------------------------------------
// Workflow endpoints
// ------------------------------------------

export function listWorkflows(token: string): Promise<WorkflowRead[]> {
  return request<WorkflowRead[]>("/workflows", {
    method: "GET",
    token,
  });
}

export function getWorkflow(
  token: string,
  workflowId: number
): Promise<WorkflowRead> {
  return request<WorkflowRead>(`/workflows/${workflowId}`, {
    method: "GET",
    token,
  });
}

export function createWorkflow(
  token: string,
  payload: WorkflowCreate
): Promise<WorkflowRead> {
  return request<WorkflowRead>("/workflows", {
    method: "POST",
    token,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function updateWorkflow(
  token: string,
  workflowId: number,
  payload: WorkflowUpdate
): Promise<WorkflowRead> {
  return request<WorkflowRead>(`/workflows/${workflowId}`, {
    method: "PUT",
    token,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteWorkflow(
  token: string,
  workflowId: number
): Promise<void> {
  return request<void>(`/workflows/${workflowId}`, {
    method: "DELETE",
    token,
  });
}
