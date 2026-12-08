import { useEffect, useState } from 'react';
import { Link, useSearchParams } from './lib/router';

export function QueryExample() {
  const params = useSearchParams();
  const [draft, setDraft] = useState('');
  const [renders, setRenders] = useState(0);
  const [snapshot, setSnapshot] = useState({ tags: '', reads: 0 });
  useEffect(() => {
    // A read stores a fresh result object, as an ordinary asynchronous query would.
    // Bound the faulty helper's feedback loop so this control terminates.
    setSnapshot(previous => previous.reads < 8
      ? { tags: params.getAll('tag').join(' / '), reads: previous.reads + 1 } : previous);
  }, [params]);
  return <main>
    <h1>Query view</h1>
    <p role="status" aria-label="Tags">{snapshot.tags}</p>
    <p role="status" aria-label="Query reads">{snapshot.reads}</p>
    <p role="status" aria-label="Renders">{renders}</p>
    <label>Query draft<input value={draft} onChange={event => setDraft(event.target.value)} /></label>
    <button onClick={() => setRenders(value => value + 1)}>Update unrelated state</button>
    <Link to="?tag=maple&tag=cedar">Ordered tags</Link>
    <Link to="#details">Jump to details</Link>
    <Link to="#">Top of page</Link>
    <div style={{ height: 1600 }} />
    <h2 id="details">Details target</h2>
    <div style={{ height: 800 }} />
  </main>;
}
