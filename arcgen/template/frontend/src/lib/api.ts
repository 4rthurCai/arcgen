// Compiler-owned JSON client. Cookies travel with every same-origin request.
import { useSyncExternalStore } from "react";

// The documented form is api(method, path, body?). Generated code often calls it like fetch,
// api(path, { method, body }), and reads result.error or payload fields on the result, so those
// shapes work too instead of failing the build (Lite stackoverflow: 12 of 32 calls were fetch-style).
type ApiData<T> = T extends null | undefined ? T : 'error' extends keyof T ? T : T & { error?: string };
export interface ApiResult<T = any> { ok: boolean; status: number; data: ApiData<T>; error?: string }
// Metadata wins over flattened fields; the complete business payload remains in data.
export type ApiResponse<T = any> = 0 extends (1 & T) ? any : ApiResult<T> &
  (T extends readonly unknown[] ? unknown : T extends object ? Omit<T, keyof ApiResult<T>> : unknown);
export interface ApiOptions {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal | null;
}

// A shared header count must follow another module's change without polling timers (a 600 ms poll in
// Lite prestashop 8d4f37c7410a) or custom events: every successful change request bumps a version.
let version = 0;
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

/** A received 2xx mutation refreshes readers after its body settles, even if reading fails. */
export function useDataVersion(): number {
  return useSyncExternalStore(subscribe, () => version);
}

export async function api<T = any>(path: string, options?: ApiOptions): Promise<ApiResponse<T>>;
export async function api<T = any>(method: string, path: string, body?: unknown): Promise<ApiResponse<T>>;
export async function api<T = any>(first: string, second?: string | ApiOptions, third?: unknown): Promise<ApiResponse<T>> {
  const fetchStyle = typeof second !== "string";
  const options = fetchStyle ? (second as ApiOptions | undefined) ?? {} : {};
  const method = (fetchStyle ? options.method ?? "GET" : first).toUpperCase();
  const path = fetchStyle ? first : (second as string);
  const body = fetchStyle ? options.body : third;
  const headers = new Headers(options.headers);
  const isNativeBody = body instanceof FormData || body instanceof Blob || body instanceof URLSearchParams
    || body instanceof ArrayBuffer || ArrayBuffer.isView(body);
  if (body !== undefined && !isNativeBody && !headers.has("Content-Type"))
    headers.set("Content-Type", "application/json");
  const response = await fetch(path, {
    method,
    signal: options.signal,
    credentials: "same-origin",
    headers,
    body: isNativeBody ? body as BodyInit : typeof body === "string" ? body : JSON.stringify(body),
  });
  let text: string;
  try {
    text = await response.text();
  } finally {
    // A received 2xx mutation may have changed server state even if its body is
    // interrupted or cancelled. Refresh peers, but preserve that read failure.
    if (response.ok && !["GET", "HEAD", "OPTIONS"].includes(method)) {
      version += 1;
      listeners.forEach((listener) => listener());
    }
  }
  let data: any = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  const fields = data && typeof data === "object" && !Array.isArray(data) ? data : {};
  const error = typeof fields.error === "string" ? fields.error : undefined;
  return { ...fields, ok: response.ok, status: response.status, data, error } as ApiResponse<T>;
}
