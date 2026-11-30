import { useEffect, useState } from "react";
import { Link, navigate, Router, useLocation, useParams } from "./lib/router";
import { SessionProvider, useSession } from "./lib/session";

function SessionProbe() {
  const { user, status, refresh, setUser, logout } = useSession();
  const [reads, setReads] = useState(0);
  const [writes, setWrites] = useState(0);
  return <main>
    <output aria-label="Identity">{status === "loading" ? "Loading" : user?.id ?? "Guest"}</output>
    <output aria-label="Reads">{reads}</output><output aria-label="Logouts">{writes}</output>
    <button onClick={() => setUser({ id: 2 })}>Sign in</button>
    <button onClick={async () => { await refresh(); setReads(n => n + 1); }}>Refresh</button>
    <button onClick={async () => { await logout(); setWrites(n => n + 1); }}>Sign out</button>
  </main>;
}

function Redirect() {
  useEffect(() => { navigate("/items/b", { replace: true }); }, []);
  return <p>Opening record</p>;
}

function Editor({ completed }: { completed: () => void }) {
  const { id, step } = useParams();
  const { search } = useLocation();
  const [draft, setDraft] = useState("");
  const [preview, setPreview] = useState("");
  const load = async () => {
    const response = await fetch("/api/preview/" + id);
    setPreview(await response.text());
    completed();
  };
  return <main>
    <h1>{id}</h1><p role="status" aria-label="View">{step || search || "default"}</p>
    <label>Draft<input value={draft} onChange={event => setDraft(event.target.value)} /></label>
    <button onClick={load}>Load preview</button><p role="status" aria-label="Preview">{preview}</p>
  </main>;
}

export function App() {
  const [done, setDone] = useState(false);
  if (location.pathname === "/session") return <SessionProvider><SessionProbe /></SessionProvider>;
  const editor = () => <Editor completed={() => setDone(true)} />;
  return <>
    <nav>
      <Link to="/items/b">Other record</Link><Link to="/items/a?view=compact">Compact view</Link>
      <Link to="/items/%61/">Same record</Link>
      <Link to="/forms/a/review">Review A</Link><Link to="/forms/b/review">Review B</Link>
    </nav>
    <label>Workspace<input /></label><p role="status" aria-label="Request">{done ? "Done" : "Idle"}</p>
    <Router routes={[
      { path: "/start", render: () => <Redirect /> },
      { path: "/items/:id", render: editor },
      { path: "/forms/:id/:step", stateParams: ["id"], render: editor },
    ]} />
  </>;
}
