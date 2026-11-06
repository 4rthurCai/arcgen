// Compiler-owned JSON client. Cookies travel with every same-origin request.
// The documented form is api(method, path, body?). Generated code often calls it like fetch,
// api(path, { method, body }), and reads result.error or payload fields on the result, so those
// shapes work too instead of failing the build (Lite stackoverflow: 12 of 32 calls were fetch-style).
export interface ApiResult<T = any> { ok: boolean; status: number; data: T & { error?: string }; error?: string }
export type ApiResponse<T = any> = ApiResult<T> & (T extends readonly unknown[] ? unknown : T extends object ? T : unknown);
export interface ApiOptions { method?: string; body?: unknown; headers?: Record<string, string> }

export async function api<T = any>(path: string, options?: ApiOptions): Promise<ApiResponse<T>>;
export async function api<T = any>(method: string, path: string, body?: unknown): Promise<ApiResponse<T>>;
export async function api<T = any>(first: string, second?: string | ApiOptions, third?: unknown): Promise<ApiResponse<T>> {
  const fetchStyle = typeof second !== "string";
  const options = fetchStyle ? (second as ApiOptions | undefined) ?? {} : {};
  const method = (fetchStyle ? options.method ?? "GET" : first).toUpperCase();
  const path = fetchStyle ? first : (second as string);
  const body = fetchStyle ? options.body : third;
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
  });
  const text = await response.text();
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
