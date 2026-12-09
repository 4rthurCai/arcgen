import { createContext, useContext, useMemo, useSyncExternalStore } from "react";
import type { AnchorHTMLAttributes, MouseEvent, ReactNode } from "react";

// Compiler-owned client-side router: real <a href> links, history navigation, :param routes.
export function navigate(to: string, options: { replace?: boolean } = {}): void {
  window.history[options.replace ? "replaceState" : "pushState"]({}, "", to);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

function subscribeToLocation(update: () => void): () => void {
  window.addEventListener("popstate", update);
  return () => window.removeEventListener("popstate", update);
}

const currentHref = () => window.location.href;

export function useLocation(): { pathname: string; search: string } {
  // Recheck the browser URL if a child's initial effect redirects before this component subscribes.
  const href = useSyncExternalStore(subscribeToLocation, currentHref);
  return useMemo(() => {
    const { pathname, search } = new URL(href);
    return { pathname, search };
  }, [href]);
}

/** Stable snapshot for the current query. Copy with new URLSearchParams(params) before editing. */
export function useSearchParams(): URLSearchParams {
  const { search } = useLocation();
  return useMemo(() => new URLSearchParams(search), [search]);
}

function staticSegmentMatches(pattern: string, segment: string): boolean {
  if (pattern === segment) return true;
  // Compare one segment, never decode a separator into another path component.
  // Authoring may use literal Unicode or an already percent-encoded path.
  let literal = pattern;
  try { literal = decodeURIComponent(pattern); } catch { /* Preserve literal percent signs. */ }
  try { return literal === decodeURIComponent(segment); }
  catch { return false; }
}

function matchPath(pattern: string, pathname: string): { params: Record<string, string>; encodedStatic: boolean } | null {
  const expected = pattern.split("/").filter(Boolean);
  const actual = pathname.split("/").filter(Boolean);
  if (expected.length !== actual.length) return null;
  const params: Record<string, string> = {};
  let encodedStatic = false;
  for (let index = 0; index < expected.length; index += 1) {
    if (expected[index].startsWith(":")) {
      try { params[expected[index].slice(1)] = decodeURIComponent(actual[index]); }
      catch { return null; }
    } else if (expected[index] !== actual[index]) {
      if (!staticSegmentMatches(expected[index], actual[index])) return null;
      encodedStatic = true;
    }
  }
  return { params, encodedStatic };
}

export function matchRoute(pattern: string, pathname: string): Record<string, string> | null {
  return matchPath(pattern, pathname)?.params ?? null;
}

const ParamsContext = createContext<Record<string, string>>({});

export function useParams<T extends Record<string, string> = Record<string, string>>(): T {
  return useContext(ParamsContext) as T;
}

export function Link({ to, onClick, ...props }: AnchorHTMLAttributes<HTMLAnchorElement> & { to: string }) {
  const handle = (event: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event);
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const anchor = event.currentTarget;
    const target = anchor.getAttribute("target") ?? document.querySelector("base[target]")?.getAttribute("target") ?? "";
    if (!anchor.hasAttribute("href") || anchor.hasAttribute("download") || (target && target.toLowerCase() !== "_self")) return;
    let destination: URL;
    try { destination = new URL(anchor.href); } catch { return; }
    const current = new URL(window.location.href);
    if (destination.origin !== current.origin || destination.protocol !== current.protocol
      || destination.username !== current.username || destination.password !== current.password) return;
    // Native fragment navigation scrolls, updates focus and emits hashchange.
    // pushState only changes the address; it cannot replace that browser behavior.
    if (destination.pathname === current.pathname && destination.search === current.search
      && destination.href.includes("#")) return;
    event.preventDefault();
    navigate(destination.href);
  };
  return <a href={to} onClick={handle} {...props} />;
}

export interface Route {
  path: string;
  render: () => ReactNode;
  /** Parameters identifying the record. Omit view or step parameters when a form spans several URLs. */
  stateParams?: readonly string[];
}

export function Router({ routes, fallback }: { routes: Route[]; fallback?: ReactNode }) {
  const { pathname } = useLocation();
  // Static segments win over parameters, so /books/new is not captured by /books/:id.
  const parameterCount = (path: string) => path.split("/").filter(segment => segment.startsWith(":")).length;
  const ordered = [...routes].sort((left, right) => parameterCount(left.path) - parameterCount(right.path));
  let selected: { route: Route; match: NonNullable<ReturnType<typeof matchPath>> } | undefined;
  for (const route of ordered) {
    if (selected && parameterCount(route.path) > parameterCount(selected.route.path)) break;
    const match = matchPath(route.path, pathname);
    if (match) {
      selected ??= { route, match };
      // Within the same specificity, preserve a previously matching literal spelling.
      if (!match.encodedStatic) { selected = { route, match }; break; }
    }
  }
  if (selected) {
    const { route, match: { params } } = selected;
    // Drafts, dialogs and pending state updates belong to this record. A query-only change keeps the page mounted.
    const names = route.stateParams;
    const keys = names?.every(name => Object.hasOwn(params, name)) ? names : Object.keys(params);
    const identity = keys.map(name => params[name]);
    const key = JSON.stringify([route.path, identity]);
    return <ParamsContext.Provider key={key} value={params}>{route.render()}</ParamsContext.Provider>;
  }
  return <>{fallback ?? <main><h1>Page not found</h1></main>}</>;
}
