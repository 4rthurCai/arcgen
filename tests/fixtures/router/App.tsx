import { useEffect, useState } from "react";
import { DialogExample } from "./DialogExample";
import { QueryExample } from "./QueryExample";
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
    <div role="menu" aria-label="Report shortcuts">
      <a role="menuitem" href="/items/native">Native report</a>
      <Link role="menuitem" to="/items/client">Client report</Link>
    </div>
    <nav>
      <Link to="/items/b">Other record</Link><Link to="/items/a?view=compact">Compact view</Link>
      <Link to="/items/%61/">Same record</Link>
      <Link to="/forms/a/review">Review A</Link><Link to="/forms/b/review">Review B</Link>
      <Link to="/report.txt" download>Download report</Link>
      <Link to="/report.txt" download="export.txt">Download named report</Link>
      <Link to="/items/b" target="_blank">Open another tab</Link>
      <Link to="/items/b" target="_self">Open current tab</Link>
      <Link to="/unused" href="/items/b">Explicit href</Link>
      <Link to="https://reference.test/example">External reference</Link>
      <Link to="/items/b" onClick={event => event.preventDefault()}>Cancelled navigation</Link>
      <Link to="/items/100%">Malformed percent</Link>
      <Link to="/items/%E0%A4%A">Malformed UTF</Link>
      <Link to="/items/100%25">Encoded percent</Link>
      <Link to="/items/first%2Fsecond">Encoded slash</Link>
      <Link to="/items/%23guide">Encoded hash</Link>
      <Link to="/items/b" href={undefined}>Absent href</Link>
      <Link to="/items/b" href="http://[">Unparseable href</Link>
      <Link to={window.location.origin.replace("://", "://reader:fixture@") + "/items/b"}>Userinfo href</Link>
      <Link to="/items/a?view=compact#summary">Compact summary</Link>
      <Link to="/forms/a/review#summary">Record summary</Link>
      <Link to="/period/UTC+05:30">Fixed period</Link>
      <Link to="/shelves/café/Leaf">Open accented shelf</Link>
      <Link to="/shelves/%63af%C3%A9/Leaf?view=compact">Encoded shelf alias</Link>
      <Link to="/gardens/garden/Leaf">Literal garden</Link>
      <Link to="/gardens/%67arden/Leaf">Encoded garden</Link>
    </nav>
    <label>Workspace<input /></label><p role="status" aria-label="Request">{done ? "Done" : "Idle"}</p>
    <Router routes={[
      { path: "/start", render: () => <Redirect /> },
      { path: "/query", render: () => <QueryExample /> },
      { path: "/items/:id", render: editor },
      { path: "/forms/:id/:step", stateParams: ["id"], render: editor },
      { path: "/period/:value", render: () => <h1>Dynamic period</h1> },
      { path: "/period/UTC+05:30", render: () => <h1>Fixed period view</h1> },
      { path: "/shelves/:section/:id", render: () => <h1>Generic shelf</h1> },
      { path: "/shelves/café/:id", render: () => <><h2>Accented shelf</h2>{editor()}</> },
      { path: "/shelves/藏书/:id", render: () => <h1>Multibyte shelf</h1> },
      { path: "/shelves/%63ounter/:id", render: () => <h1>Encoded static shelf</h1> },
      { path: "/shelves/100%/:id", render: () => <h1>Percent shelf</h1> },
      { path: "/shelves/a%2Fb/:id", render: () => <h1>Slash shelf</h1> },
      { path: "/gardens/%67arden/:id", render: () => <h1>Encoded garden view</h1> },
      { path: "/gardens/garden/:id", render: () => <h1>Literal garden view</h1> },
      { path: "/bays/café/:id", render: () => <h1>Literal bay</h1> },
      { path: "/bays/caf%C3%A9/:id", render: () => <h1>Encoded bay</h1> },
      { path: "/verbatim/%C3/:id", render: () => <h1>Verbatim static spelling</h1> },
    ]} />
  </>;
}
