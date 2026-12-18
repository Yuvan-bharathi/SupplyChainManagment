export class ApiError extends Error {
  status: number;
  code: string;
  details?: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export interface ApiContextHeaders {
  tenantId: string;
  plantId: string;
  devUserId?: string;
  devRole?: string;
}

class HttpApiClient {
  private baseUrl: string = (import.meta as any).env?.VITE_API_BASE_URL || '/api/v1';
  private context: ApiContextHeaders = {
    tenantId: 'T001',
    plantId: 'P01',
  };
  private inFlightGets = new Map<string, Promise<unknown>>();
  private getCache = new Map<string, { ts: number; data: unknown }>();
  private readonly GET_CACHE_TTL_MS = 2000;

  public setContext(next: Partial<ApiContextHeaders>): void {
    this.context = { ...this.context, ...next };
  }

  public getContext(): ApiContextHeaders {
    return { ...this.context };
  }

  private buildHeaders(extra?: Record<string, string>): Record<string, string> {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      'X-Tenant-Id': this.context.tenantId,
      'X-Plant-Id': this.context.plantId,
      ...extra,
    };

    // Dev impersonation headers strictly isolated behind compile-time DEV guard
    if (import.meta.env.DEV) {
      if (this.context.devUserId) headers['X-Dev-User-Id'] = this.context.devUserId;
      if (this.context.devRole) headers['X-Dev-Role'] = this.context.devRole;
    }

    return headers;
  }

  public async request<T>(
    method: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE',
    path: string,
    options?: {
      query?: Record<string, string | number | boolean | undefined>;
      body?: unknown;
      idempotencyKey?: string;
    }
  ): Promise<T> {
    const url = new URL(`${this.baseUrl}${path}`, window.location.origin);
    if (options?.query) {
      for (const [k, v] of Object.entries(options.query)) {
        if (v !== undefined && v !== '') {
          url.searchParams.set(k, String(v));
        }
      }
    }

    const urlStr = url.toString();

    if (method === 'GET') {
      const cached = this.getCache.get(urlStr);
      if (cached && Date.now() - cached.ts < this.GET_CACHE_TTL_MS) {
        return cached.data as T;
      }
      const existing = this.inFlightGets.get(urlStr);
      if (existing) {
        return existing as Promise<T>;
      }
    } else {
      this.getCache.clear();
    }

    const extraHeaders: Record<string, string> = {};
    if (options?.idempotencyKey) {
      extraHeaders['Idempotency-Key'] = options.idempotencyKey;
    }

    const run = async (): Promise<T> => {
      const response = await fetch(urlStr, {
        method,
        credentials: 'include',
        headers: this.buildHeaders(extraHeaders),
        body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
      });

      const contentType = response.headers.get('content-type') || '';
      const payload = contentType.includes('application/json')
        ? await response.json()
        : await response.text();

      if (!response.ok) {
        const message =
          (typeof payload === 'object' && payload !== null && (payload as any)?.error?.message) ||
          (typeof payload === 'object' && payload !== null && (payload as any)?.detail) ||
          `API request failed with status ${response.status}`;
        const code =
          (typeof payload === 'object' && payload !== null && (payload as any)?.error?.code) ||
          `HTTP_${response.status}`;
        const details =
          typeof payload === 'object' && payload !== null ? (payload as any)?.error?.details : undefined;

        throw new ApiError(response.status, code, message, details);
      }

      const unwrapped =
        typeof payload === 'object' && payload !== null && 'data' in payload && (payload as any).data !== undefined
          ? (payload as any).data
          : payload;
      if (method === 'GET') {
        this.getCache.set(urlStr, { ts: Date.now(), data: unwrapped });
      }
      return unwrapped as T;
    };

    if (method === 'GET') {
      const promise = run().finally(() => {
        this.inFlightGets.delete(urlStr);
      });
      this.inFlightGets.set(urlStr, promise);
      return promise;
    }

    return run();
  }

  /**
   * Opens a long-lived streaming response (Server-Sent Events) with the same context headers as normal
   * calls. EventSource cannot send custom headers, so streams are read through fetch instead.
   */
  public async openStream(
    path: string,
    options: { query?: Record<string, string | undefined>; signal?: AbortSignal; lastEventId?: string } = {},
  ): Promise<Response> {
    const url = new URL(`${this.baseUrl}${path}`, window.location.origin);
    for (const [k, v] of Object.entries(options.query ?? {})) {
      if (v) url.searchParams.set(k, v);
    }
    const extra: Record<string, string> = { Accept: 'text/event-stream' };
    if (options.lastEventId) extra['Last-Event-ID'] = options.lastEventId;
    const response = await fetch(url.toString(), {
      method: 'GET',
      credentials: 'include',
      headers: this.buildHeaders(extra),
      signal: options.signal,
    });
    if (!response.ok || !response.body) {
      const json = await response.json().catch(() => null);
      throw new ApiError(response.status, json?.error?.code || 'HTTP_ERROR', json?.error?.message || `Stream failed with status ${response.status}`);
    }
    return response;
  }

  public get<T>(path: string, query?: Record<string, string | number | boolean | undefined>): Promise<T> {
    return this.request<T>('GET', path, { query });
  }

  public post<T>(path: string, body?: unknown, idempotencyKey?: string): Promise<T> {
    return this.request<T>('POST', path, { body, idempotencyKey });
  }

  public patch<T>(path: string, body?: unknown, idempotencyKey?: string): Promise<T> {
    return this.request<T>('PATCH', path, { body, idempotencyKey });
  }

  public delete<T>(path: string): Promise<T> {
    return this.request<T>('DELETE', path);
  }
}

export const apiClient = new HttpApiClient();
