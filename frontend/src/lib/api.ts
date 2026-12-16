/** API client for the Lab RAG FastAPI backend. */

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE?.replace(/\/$/, "") || "";

export const TOKEN_KEY = "lab_rag_access_token";

export interface AuthUser {
  username: string;
  role: "admin" | "user";
  auth_method?: string;
  agent_email?: string;
}

export interface HealthStats {
  status: string;
  documents: number;
  parent_chunks: number;
  child_vectors: number;
}

export interface DocumentRecord {
  doc_id: string;
  file_path: string;
  file_name: string;
  doc_type: string;
  project: string;
  year: number | null;
  updated_at: string;
}

export interface UserRecord {
  username: string;
  role: "admin" | "user";
  is_active: number;
  agent_email?: string | null;
  created_at: string;
  last_login_at: string | null;
}

export interface RetrieveHit {
  citation_id: number;
  doc_id: string;
  parent_id: string;
  file_name: string;
  file_path: string;
  project: string;
  doc_type: string;
  section_path: string;
  page_start: number | null;
  page_end: number | null;
  score: number;
  content: string;
}

export function getToken(): string {
  if (typeof window === "undefined") return "";
  return window.localStorage.getItem(TOKEN_KEY) || "";
}

export function setToken(token: string): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  if (typeof window === "undefined") return;
  window.localStorage.removeItem(TOKEN_KEY);
}

export async function apiFetch(
  path: string,
  options: RequestInit = {}
): Promise<Response> {
  const headers = new Headers(options.headers || {});
  const token = getToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  return fetch(`${API_BASE}${path}`, { ...options, headers });
}
