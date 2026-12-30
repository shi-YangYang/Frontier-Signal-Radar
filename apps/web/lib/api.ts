export type ApiMeta = {
  traceId?: string;
  asOf?: string;
  nextCursor?: string | null;
  [key: string]: unknown;
};

export type FieldErrors = Record<string, string[]>;

export type ApiEnvelope<T> = {
  data: T;
  meta: ApiMeta;
  status: number;
};

type UnknownRecord = Record<string, unknown>;

const WRITE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

const STATUS_MESSAGES: Record<number, string> = {
  400: "请求内容有误，请检查后重试",
  401: "登录已失效，请重新登录",
  403: "当前账号无权执行此操作",
  404: "内容不可用或无权访问",
  409: "内容已被其他人更新，请刷新后再试",
  410: "该内容已过期或不可用",
  422: "请检查填写内容",
  429: "操作过于频繁，请稍后重试",
  500: "服务暂时不可用，请稍后重试",
  502: "服务暂时不可用，请稍后重试",
  503: "服务暂时不可用，请稍后重试",
  504: "服务响应超时，请稍后重试",
};

function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function normalizeFieldErrors(input: unknown): FieldErrors {
  const out: FieldErrors = {};
  if (Array.isArray(input)) {
    for (const item of input) {
      if (!isRecord(item)) continue;
      const key = String(item.field ?? item.loc ?? item.path ?? item.name ?? "form");
      const message = String(item.message ?? item.msg ?? "填写有误");
      const existing = out[key] ?? [];
      out[key] = [...existing, message];
    }
    return out;
  }
  if (!isRecord(input)) return out;
  for (const [key, value] of Object.entries(input)) {
    if (Array.isArray(value)) {
      const messages = value
        .map((entry) =>
          isRecord(entry)
            ? String(entry.message ?? entry.msg ?? JSON.stringify(entry))
            : String(entry),
        )
        .filter(Boolean);
      if (messages.length) out[key] = messages;
    } else if (typeof value === "string" && value) {
      out[key] = [value];
    }
  }
  return out;
}

export class ApiError extends Error {
  code: string;
  status: number;
  fieldErrors: FieldErrors;
  traceId?: string;
  retryable: boolean;
  details?: unknown;

  constructor(
    message: string,
    init: {
      code?: string;
      status?: number;
      fieldErrors?: unknown;
      traceId?: string;
      retryable?: boolean;
      details?: unknown;
    } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.code = init.code ?? "api_error";
    this.status = init.status ?? 0;
    this.fieldErrors = normalizeFieldErrors(init.fieldErrors);
    this.traceId = init.traceId;
    this.retryable = init.retryable ?? false;
    this.details = init.details;
  }
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  if (error instanceof DOMException && error.name === "AbortError") {
    return new ApiError("请求已取消", { code: "aborted", retryable: true });
  }
  if (error instanceof Error) {
    return new ApiError(error.message || "网络连接失败，请检查网络后重试", {
      code: "network_error",
      status: 0,
      retryable: true,
    });
  }
  return new ApiError("请求失败，请稍后重试", { code: "unknown_error", retryable: true });
}

export function isAbortError(error: unknown): boolean {
  return (
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof ApiError && error.code === "aborted")
  );
}

export function apiErrorMessage(error: unknown, fallback = "请求失败，请稍后重试"): string {
  const apiError = toApiError(error);
  if (apiError.message) return apiError.message;
  return fallback;
}

/** First field error for any of the provided keys (also supports dotted / bracket paths). */
export function fieldError(error: unknown, ...keys: string[]): string | undefined {
  if (!(error instanceof ApiError)) return undefined;
  const entries = Object.entries(error.fieldErrors);
  for (const key of keys) {
    const direct = error.fieldErrors[key];
    if (direct?.length) return direct[0];
    const match = entries.find(([path]) => path === key || path.endsWith(`.${key}`) || path.endsWith(`[${key}]`));
    if (match?.[1]?.length) return match[1][0];
  }
  return undefined;
}

export function withQuery(path: string, params: Record<string, string | number | boolean | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") continue;
    search.set(key, String(value));
  }
  const query = search.toString();
  return query ? `${path}${path.includes("?") ? "&" : "?"}${query}` : path;
}

function resolvePath(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  if (path.startsWith("/api/")) return path;
  return `/api/v1${path.startsWith("/") ? "" : "/"}${path}`;
}

function readCookie(name: string): string | undefined {
  if (typeof document === "undefined") return undefined;
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      try {
        return decodeURIComponent(trimmed.slice(prefix.length));
      } catch {
        return trimmed.slice(prefix.length);
      }
    }
  }
  return undefined;
}

function makeIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

function isRawBody(value: unknown): value is BodyInit {
  return (
    typeof value === "string" ||
    (typeof FormData !== "undefined" && value instanceof FormData) ||
    (typeof Blob !== "undefined" && value instanceof Blob) ||
    (typeof URLSearchParams !== "undefined" && value instanceof URLSearchParams) ||
    (typeof ArrayBuffer !== "undefined" && (value instanceof ArrayBuffer || ArrayBuffer.isView(value))) ||
    (typeof ReadableStream !== "undefined" && value instanceof ReadableStream)
  );
}

export type ApiRequestOptions = Omit<RequestInit, "method" | "body"> & {
  method?: string;
  body?: unknown;
  /** Override the automatically generated idempotency key. */
  idempotencyKey?: string;
  skipIdempotency?: boolean;
  skipAuthRedirect?: boolean;
  skipCsrf?: boolean;
};

async function parsePayload(response: Response): Promise<unknown> {
  if (response.status === 204 || response.status === 205) return undefined;
  const text = await response.text();
  if (!text) return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

function buildError(payload: unknown, status: number, fallbackMessage?: string): ApiError {
  if (isRecord(payload)) {
    const nested = isRecord(payload.error) ? payload.error : payload;
    const code = String(nested.code ?? `http_${status}`);
    const message = String(
      nested.message ?? nested.detail ?? fallbackMessage ?? STATUS_MESSAGES[status] ?? "请求失败，请稍后重试",
    );
    return new ApiError(message, {
      code,
      status,
      fieldErrors: nested.fieldErrors ?? nested.field_errors ?? nested.fields ?? nested.details,
      traceId:
        nested.traceId !== undefined
          ? String(nested.traceId)
          : isRecord(payload.meta) && payload.meta.traceId !== undefined
            ? String(payload.meta.traceId)
            : undefined,
      retryable: Boolean(nested.retryable ?? (status === 429 || status >= 500)),
      details: nested,
    });
  }
  return new ApiError(fallbackMessage ?? STATUS_MESSAGES[status] ?? "请求失败，请稍后重试", {
    status,
    retryable: status === 429 || status >= 500,
    details: payload,
  });
}

/**
 * Unified API client for /api/v1.
 * - sends cookies and the double-submit CSRF token on write requests
 * - generates an Idempotency-Key for write requests (unless skipped)
 * - unwraps `{data, meta}` and throws `ApiError` for `{error}`
 * - redirects to /login on 401 (except auth requests / when skipped)
 */
export async function apiFetch<T = unknown>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<ApiEnvelope<T>> {
  const method = (options.method ?? "GET").toUpperCase();
  const headers = new Headers(options.headers);
  const url = resolvePath(path);
  if (!headers.has("Accept")) headers.set("Accept", "application/json");

  if (WRITE_METHODS.has(method)) {
    if (!options.skipCsrf) {
      const csrf = readCookie("fsr_csrf");
      if (csrf && !headers.has("X-CSRF-Token")) headers.set("X-CSRF-Token", csrf);
    }
    if (!options.skipIdempotency && !headers.has("Idempotency-Key")) {
      headers.set("Idempotency-Key", options.idempotencyKey ?? makeIdempotencyKey());
    }
  }

  let body: BodyInit | undefined;
  if (options.body !== undefined) {
    if (isRawBody(options.body)) {
      body = options.body;
    } else {
      body = JSON.stringify(options.body);
      if (!headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    }
  }

  let response: Response;
  try {
    response = await fetch(url, {
      ...options,
      method,
      headers,
      body,
      credentials: "include",
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError("请求已取消", { code: "aborted", retryable: true });
    }
    throw new ApiError("网络连接失败，请检查网络后重试", {
      code: "network_error",
      status: 0,
      retryable: true,
    });
  }

  const payload = await parsePayload(response);

  if (!response.ok) {
    const error = buildError(payload, response.status);
    const isAuthEndpoint = path.startsWith("/auth/");
    if (
      response.status === 401 &&
      !options.skipAuthRedirect &&
      !isAuthEndpoint &&
      typeof window !== "undefined"
    ) {
      const here = `${window.location.pathname}${window.location.search}`;
      if (window.location.pathname !== "/login") {
        window.location.assign(`/login?next=${encodeURIComponent(here)}`);
      }
    }
    throw error;
  }

  if (isRecord(payload) && "data" in payload) {
    const meta = isRecord(payload.meta) ? (payload.meta as ApiMeta) : {};
    return { data: payload.data as T, meta, status: response.status };
  }

  return { data: payload as T, meta: {}, status: response.status };
}

export function get<T = unknown>(path: string, options: ApiRequestOptions = {}) {
  return apiFetch<T>(path, { ...options, method: "GET" });
}

export function post<T = unknown>(path: string, body?: unknown, options: ApiRequestOptions = {}) {
  return apiFetch<T>(path, { ...options, method: "POST", body: body ?? {} });
}

export function patch<T = unknown>(path: string, body?: unknown, options: ApiRequestOptions = {}) {
  return apiFetch<T>(path, { ...options, method: "PATCH", body: body ?? {} });
}

export function put<T = unknown>(path: string, body?: unknown, options: ApiRequestOptions = {}) {
  return apiFetch<T>(path, { ...options, method: "PUT", body: body ?? {} });
}

export function del<T = unknown>(path: string, options: ApiRequestOptions = {}) {
  return apiFetch<T>(path, { ...options, method: "DELETE" });
}

function filenameFromDisposition(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const utf8 = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (utf8?.[1]) {
    try {
      return decodeURIComponent(utf8[1].trim());
    } catch {
      return utf8[1].trim();
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header);
  return plain?.[1]?.trim() || fallback;
}

/** Authorized file download (re-checks session, triggers browser save). */
export async function downloadFile(path: string, fallbackName = "download"): Promise<string> {
  let response: Response;
  try {
    response = await fetch(resolvePath(path), { credentials: "include", cache: "no-store" });
  } catch {
    throw new ApiError("网络连接失败，请检查网络后重试", { code: "network_error", retryable: true });
  }
  if (!response.ok) {
    const payload = await parsePayload(response).catch(() => undefined);
    const error = buildError(payload, response.status);
    if (response.status === 401 && typeof window !== "undefined" && window.location.pathname !== "/login") {
      window.location.assign(`/login?next=${encodeURIComponent(`${window.location.pathname}${window.location.search}`)}`);
    }
    throw error;
  }
  const blob = await response.blob();
  const filename = filenameFromDisposition(response.headers.get("content-disposition"), fallbackName);
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = objectUrl;
  anchor.download = filename;
  anchor.rel = "noopener";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
  return filename;
}
