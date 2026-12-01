import { useEffect, useState } from "react";
import { DialogExample } from "./DialogExample";
import { Link, navigate, Router, useLocation, useParams } from "./lib/router";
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
  const editor = () => <Editor completed={() => setDone(true)} />;
  return <>
    <DialogExample />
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
