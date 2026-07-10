/**
 * Typed API client with bearer auth + transparent refresh-token rotation.
 * The access token lives in memory/localStorage; the refresh token is an
 * httpOnly cookie scoped to /api/auth, so it never touches JS.
 */

export const API_URL = process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "";

export class ApiError extends Error {
  status: number;
  code: string;
  details?: unknown;

  constructor(status: number, message: string, code = "api_error", details?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

const TOKEN_KEY = "catalyst.access_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string | null) {
  if (typeof window === "undefined") return;
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
}

let refreshPromise: Promise<boolean> | null = null;

async function tryRefresh(): Promise<boolean> {
  if (!refreshPromise) {
    refreshPromise = (async () => {
      try {
        const res = await fetch(`${API_URL}/api/auth/refresh`, {
          method: "POST",
          credentials: "include",
        });
        if (!res.ok) return false;
        const data = await res.json();
        setToken(data.access_token);
        return true;
      } catch {
        return false;
      } finally {
        refreshPromise = null;
      }
    })();
  }
  return refreshPromise;
}

interface RequestOptions {
  method?: string;
  body?: unknown;
  formData?: FormData;
  params?: Record<string, unknown>;
  signal?: AbortSignal;
  raw?: boolean;
}

async function request<T>(path: string, opts: RequestOptions = {}, retried = false): Promise<T> {
  const url =
    typeof window === "undefined"
      ? new URL(`${API_URL || "http://localhost:3000"}${path}`)
      : new URL(`${API_URL}${path}`, window.location.origin);
  if (opts.params) {
    for (const [key, value] of Object.entries(opts.params)) {
      if (value === undefined || value === null || value === "") continue;
      if (Array.isArray(value)) value.forEach((v) => url.searchParams.append(key, String(v)));
      else url.searchParams.set(key, String(value));
    }
  }

  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  if (opts.body !== undefined) headers["Content-Type"] = "application/json";

  const res = await fetch(url.toString(), {
    method: opts.method || (opts.body !== undefined || opts.formData ? "POST" : "GET"),
    headers,
    credentials: "include",
    body: opts.formData ?? (opts.body !== undefined ? JSON.stringify(opts.body) : undefined),
    signal: opts.signal,
  });

  if (res.status === 401 && !retried && !path.startsWith("/api/auth/login")) {
    const refreshed = await tryRefresh();
    if (refreshed) return request<T>(path, opts, true);
    setToken(null);
    if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
      window.location.href = "/login";
    }
    throw new ApiError(401, "Session expired", "unauthorized");
  }

  if (opts.raw) return res as unknown as T;

  if (res.status === 204) return undefined as T;

  let payload: any = null;
  const text = await res.text();
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = text;
    }
  }

  if (typeof payload === "string" && /^<!doctype html|^<html/i.test(payload.trim())) {
    throw new ApiError(
      502,
      "The frontend received an HTML page instead of a JSON response from the API. Make sure FastAPI is running on http://localhost:8000 and restart Next.js.",
      "invalid_api_response",
    );
  }

  if (!res.ok) {
    const detail =
      payload?.error?.message || payload?.detail || (typeof payload === "string" ? payload : res.statusText);
    throw new ApiError(
      res.status,
      typeof detail === "string" ? detail : JSON.stringify(detail),
      payload?.error?.code || "api_error",
      payload?.error?.details ?? payload?.detail,
    );
  }
  return payload as T;
}

export const api = {
  get: <T>(path: string, params?: Record<string, unknown>, signal?: AbortSignal) =>
    request<T>(path, { params, signal }),
  post: <T>(path: string, body?: unknown, params?: Record<string, unknown>) =>
    request<T>(path, { method: "POST", body, params }),
  put: <T>(path: string, body?: unknown) => request<T>(path, { method: "PUT", body }),
  patch: <T>(path: string, body?: unknown) => request<T>(path, { method: "PATCH", body }),
  delete: <T>(path: string) => request<T>(path, { method: "DELETE" }),
  upload: <T>(path: string, formData: FormData, params?: Record<string, unknown>) =>
    request<T>(path, { method: "POST", formData, params }),
  download: (path: string) => request<Response>(path, { raw: true }),
};

export interface Paged<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}
