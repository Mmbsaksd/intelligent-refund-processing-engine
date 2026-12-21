import type { PolicyIngestionJob, PolicyQueryResponse } from '../types/api';

const BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '');
const TOKEN_STORAGE_KEY = 'refund_engine_access_token';

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

function getBearerToken(): string | null {
  const fromStorage = localStorage.getItem(TOKEN_STORAGE_KEY);
  if (fromStorage) return fromStorage;
  const fromEnv = import.meta.env.VITE_API_BEARER_TOKEN;
  return fromEnv ? String(fromEnv).trim() : null;
}

let pendingDevTokenPromise: Promise<string | null> | null = null;

async function obtainDevToken(): Promise<string | null> {
  if (pendingDevTokenPromise) {
    return pendingDevTokenPromise;
  }
  pendingDevTokenPromise = (async () => {
    try {
      const res = await fetch(`${BASE_URL}/api/v1/auth/dev-token`, {
        method: 'POST',
      });
      if (!res.ok) {
        return null;
      }
      const data = (await res.json()) as { access_token?: string };
      if (typeof data?.access_token === 'string' && data.access_token.trim()) {
        localStorage.setItem(TOKEN_STORAGE_KEY, data.access_token);
        return data.access_token;
      }
      return null;
    } catch {
      return null;
    } finally {
      pendingDevTokenPromise = null;
    }
  })();
  return pendingDevTokenPromise;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers ?? {});
  let token = getBearerToken();
  if (!token && !headers.has('Authorization')) {
    token = await obtainDevToken();
  }
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  const response = await fetch(`${BASE_URL}${path}`, {
    ...init,
    headers,
  });

  if (!response.ok) {
    if (response.status === 401) {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
    let detail = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      if (typeof body?.detail === 'string') {
        detail = body.detail;
      }
    } catch {
      // Keep default HTTP status message
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

export const api = {
  ingestDocument: (file: File): Promise<PolicyIngestionJob> => {
    const form = new FormData();
    form.append('file', file);
    return request<PolicyIngestionJob>('/api/v1/policies/ingest/async', {
      method: 'POST',
      body: form,
    });
  },
  getIngestionJob: (jobId: string): Promise<PolicyIngestionJob> =>
    request<PolicyIngestionJob>(`/api/v1/policies/jobs/${encodeURIComponent(jobId)}`),
  queryPolicy: (query: string, topK = 5): Promise<PolicyQueryResponse> =>
    request<PolicyQueryResponse>('/api/v1/agent/policy/query', {
      method: 'POST',
      body: JSON.stringify({ query, top_k: topK }),
    }),
  queryPolicyMultimodal: (
    query: string,
    image: File,
    topK = 5,
  ): Promise<PolicyQueryResponse> => {
    const form = new FormData();
    form.append('query', query);
    form.append('top_k', String(topK));
    form.append('image', image);
    return request<PolicyQueryResponse>('/api/v1/agent/policy/query/multimodal', {
      method: 'POST',
      body: form,
    });
  },
};
