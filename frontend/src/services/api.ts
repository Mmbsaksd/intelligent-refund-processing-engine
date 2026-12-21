import type {
  AuthTokenResponse,
  AuthUser,
  PolicyIngestionJob,
  PolicyQueryResponse,
  RegisterResponse,
} from '../types/api';

const BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '');
const TOKEN_STORAGE_KEY = 'refund_engine_access_token';

type UnauthorizedListener = (detail: string) => void;
let unauthorizedListener: UnauthorizedListener | null = null;

export function setUnauthorizedListener(listener: UnauthorizedListener | null): void {
  unauthorizedListener = listener;
}

export function getStoredToken(): string | null {
  const fromStorage = localStorage.getItem(TOKEN_STORAGE_KEY);
  if (fromStorage && fromStorage.trim()) return fromStorage.trim();
  const fromEnv = import.meta.env.VITE_API_BEARER_TOKEN;
  return fromEnv ? String(fromEnv).trim() : null;
}

export function setStoredToken(token: string): void {
  localStorage.setItem(TOKEN_STORAGE_KEY, token);
}

export function clearStoredToken(): void {
  localStorage.removeItem(TOKEN_STORAGE_KEY);
}

export class ApiError extends Error {
  status: number;
  detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.status = status;
    this.detail = detail;
  }
}

function extractErrorDetail(body: unknown, fallbackStatus: number): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === 'string' && detail.trim()) {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const messages = detail
        .map((item) =>
          item && typeof item === 'object' && 'msg' in item
            ? String((item as { msg: unknown }).msg)
            : '',
        )
        .filter(Boolean);
      if (messages.length > 0) {
        return messages.join('; ');
      }
    }
  }
  return `Request failed (${fallbackStatus})`;
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  options: { requiresAuth?: boolean } = { requiresAuth: true },
): Promise<T> {
  const headers = new Headers(init.headers ?? {});
  const requiresAuth = options.requiresAuth !== false;

  if (requiresAuth) {
    const token = getStoredToken();
    if (token && !headers.has('Authorization')) {
      headers.set('Authorization', `Bearer ${token}`);
    }
  }

  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }

  let response: Response;
  try {
    response = await fetch(`${BASE_URL}${path}`, {
      ...init,
      headers,
    });
  } catch {
    throw new ApiError(0, 'Unable to reach the server. Check that the backend is running.');
  }

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = await response.json();
      detail = extractErrorDetail(body, response.status);
    } catch {
      // Keep default HTTP status message
    }

    if (response.status === 401 && requiresAuth) {
      clearStoredToken();
      if (unauthorizedListener) {
        unauthorizedListener(detail);
      }
    }
    throw new ApiError(response.status, detail);
  }

  return (await response.json()) as T;
}

export const api = {
  login: (username: string, password: string): Promise<AuthTokenResponse> =>
    request<AuthTokenResponse>(
      '/api/v1/auth/login',
      {
        method: 'POST',
        body: JSON.stringify({ username, password }),
      },
      { requiresAuth: false },
    ),

  register: (email: string, password: string): Promise<RegisterResponse> =>
    request<RegisterResponse>(
      '/api/v1/auth/register',
      {
        method: 'POST',
        body: JSON.stringify({ email, password }),
      },
      { requiresAuth: false },
    ),

  getCurrentUser: (): Promise<AuthUser> =>
    request<AuthUser>('/api/v1/auth/me', { method: 'GET' }),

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
