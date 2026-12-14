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
      signal?: AbortSignal;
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

    const extraHeaders: Record<string, string> = {};
    if (options?.idempotencyKey) {
      extraHeaders['Idempotency-Key'] = options.idempotencyKey;
    }

    const response = await fetch(url.toString(), {
      method,
      credentials: 'include',
      headers: this.buildHeaders(extraHeaders),
      body: options?.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: options?.signal,
    });

    const json = await response.json().catch(() => null);

    if (!response.ok || (json && json.ok === false)) {
      const errObj = json?.error;
      throw new ApiError(
        response.status,
        errObj?.code || 'HTTP_ERROR',
        errObj?.message || `API request failed with status ${response.status}`,
        errObj?.details
      );
    }

    return (json?.data ?? json) as T;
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

  public get<T>(
    path: string,
    query?: Record<string, string | number | boolean | undefined>,
    signal?: AbortSignal,
  ): Promise<T> {
    return this.request<T>('GET', path, { query, signal });
  }

  public post<T>(
    path: string,
    body?: unknown,
    idempotencyKey?: string,
    signal?: AbortSignal,
  ): Promise<T> {
    return this.request<T>('POST', path, { body, idempotencyKey, signal });
  }

  public patch<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
    return this.request<T>('PATCH', path, { body, signal });
  }

  public delete<T>(path: string, signal?: AbortSignal): Promise<T> {
    return this.request<T>('DELETE', path, { signal });
  }

  public async postForm<T>(path: string, formData: FormData, idempotencyKey?: string): Promise<T> {
    const url = new URL(`${this.baseUrl}${path}`, window.location.origin);
    const headers = this.buildHeaders(idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : undefined);
    delete headers['Content-Type'];
    const response = await fetch(url.toString(), {
      method: 'POST',
      credentials: 'include',
      headers,
      body: formData,
    });
    const json = await response.json().catch(() => null);
    if (!response.ok || (json && json.ok === false)) {
      const errObj = json?.error;
      throw new ApiError(
        response.status,
        errObj?.code || 'HTTP_ERROR',
        errObj?.message || `Request failed with status ${response.status}`,
        errObj?.details,
      );
    }
    if (json && typeof json === 'object' && 'data' in json && json.data !== undefined) {
      return json.data as T;
    }
    return json as T;
  }
}

export const apiClient = new HttpApiClient();
