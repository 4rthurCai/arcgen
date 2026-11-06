import { createContext, useContext, useEffect, useState } from "react";
import type { AnchorHTMLAttributes, MouseEvent, ReactNode } from "react";

// Compiler-owned client-side router: real <a href> links, history navigation, :param routes.
export function navigate(to: string, options: { replace?: boolean } = {}): void {
  window.history[options.replace ? "replaceState" : "pushState"]({}, "", to);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function useLocation(): { pathname: string; search: string } {
  const [location, setLocation] = useState({ pathname: window.location.pathname, search: window.location.search });
  useEffect(() => {
    const update = () => setLocation({ pathname: window.location.pathname, search: window.location.search });
    window.addEventListener("popstate", update);
    return () => window.removeEventListener("popstate", update);
  }, []);
  return location;
}

export function useSearchParams(): URLSearchParams {
  return new URLSearchParams(useLocation().search);
}

export function matchRoute(pattern: string, pathname: string): Record<string, string> | null {
  const expected = pattern.split("/").filter(Boolean);
  const actual = pathname.split("/").filter(Boolean);
  if (expected.length !== actual.length) return null;
  const params: Record<string, string> = {};
  for (let index = 0; index < expected.length; index += 1) {
    if (expected[index].startsWith(":")) params[expected[index].slice(1)] = decodeURIComponent(actual[index]);
    else if (expected[index] !== actual[index]) return null;
  }
  return params;
}

const ParamsContext = createContext<Record<string, string>>({});

export function useParams<T extends Record<string, string> = Record<string, string>>(): T {
  return useContext(ParamsContext) as T;
}

export function Link({ to, onClick, ...props }: AnchorHTMLAttributes<HTMLAnchorElement> & { to: string }) {
  const handle = (event: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(event);
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(to);
  };
  return <a href={to} onClick={handle} {...props} />;
}

export interface Route { path: string; render: () => ReactNode }

export function Router({ routes, fallback }: { routes: Route[]; fallback?: ReactNode }) {
  const { pathname } = useLocation();
  // Static segments win over parameters, so /books/new is not captured by /books/:id.
  const ordered = [...routes].sort((left, right) => left.path.split(":").length - right.path.split(":").length);
  for (const route of ordered) {
    const params = matchRoute(route.path, pathname);
    if (params) return <ParamsContext.Provider key={route.path} value={params}>{route.render()}</ParamsContext.Provider>;
  }
  return <>{fallback ?? <main><h1>Page not found</h1></main>}</>;
}
