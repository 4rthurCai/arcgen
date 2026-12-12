// Optional compiler-owned GET state. Forms and mutations remain application-owned.
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, useDataVersion } from "./api";
import { useLocation } from "./router";

export interface ApiResource<T> {
  data: T | null;
  error: string | null;
  /** Visible result's HTTP status. Zero during idle, cleared reads and network failure. */
  status: number;
  /** A current read is pending. Same-scope data may be the previous confirmed value. */
  loading: boolean;
  reload: () => void;
}

interface Scope { url: string | null; identity: string | number }
interface Request { scope: Scope; version: number; revision: number }
interface Snapshot<T> { request: Request; data: T | null; error: string | null; status: number }

/**
 * Read the exact URL, refresh after api mutations, and exclude superseded replies.
 * Relative URLs follow the browser's document base across router navigation.
 * Pass a stable non-secret identity for account/tenant/access changes not in the URL.
 * Use null URL while that identity is unknown or reading is disabled. No auth is inferred.
 * A new scope immediately hides old state. For a refresh within a scope, "retain"
 * keeps the last result until completion. Use "clear" for access-sensitive reads
 * to hide previous data, status and errors on the first render of each refresh.
 * Neither mode observes remote changes by itself. Keep editable drafts separately.
 * This is per-mount state, not a cache, retry policy, payload validator or mutation API.
 */
export function useApiResource<T = unknown>(
  url: string | null, identity: string | number = "", refresh: "retain" | "clear" = "retain",
): ApiResource<T> {
  useLocation(); // A persistent reader must observe navigation even if its URL prop stays relative.
  const version = useDataVersion();
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision(value => value + 1), []);
  // Object identity distinguishes separate visits even when A -> B -> A has the same URL.
  let resolved = url;
  if (url !== null) {
    try {
      const target = new URL(url, document.baseURI);
      target.hash = ""; // Fragments are not part of the HTTP request.
      resolved = target.href;
    } catch { /* Let api report invalid input through the existing failure state. */ }
  }
  const scope = useMemo(() => ({ url: resolved, identity }), [resolved, identity]);
  const request = useMemo(() => ({ scope, version, revision }), [scope, version, revision]);
  const [snapshot, setSnapshot] = useState<Snapshot<T> | null>(null);

  useEffect(() => {
    if (request.scope.url === null) {
      setSnapshot(null);
      return;
    }
    let active = true;
    const controller = new AbortController();
    api<T>(request.scope.url, { signal: controller.signal }).then(result => {
      if (active) setSnapshot({ request, status: result.status,
        data: result.ok ? result.data ?? null : null,
        error: result.ok ? null : result.error || `Request failed (${result.status})` });
    }, error => {
      if (active) setSnapshot({ request, status: 0, data: null,
        error: error instanceof Error && error.message ? error.message : "Request failed" });
    });
    return () => { active = false; controller.abort(); };
  }, [request]);

  // Project before effects run: a render for a new scope must never expose the old result.
  const current = url !== null && snapshot?.request.scope === scope &&
    (refresh === "retain" || snapshot.request === request) ? snapshot : null;
  return {
    data: current?.data ?? null,
    error: current?.error ?? null,
    status: current?.status ?? 0,
    loading: url !== null && current?.request !== request,
    reload,
  };
}
