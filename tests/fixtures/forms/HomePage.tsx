import {useState} from 'react';

// A printed example must not acquire attributes: <form><input type="password" /></form>
const example = '<form><input type="password" /></form>';
const template = `<form noValidate={false}><input type="password" /></form>`;

export default function HomePage() {
  const [shown, setShown] = useState(false);
  const [saved, setSaved] = useState('');
  const checkbox = {type: 'checkbox' as const};
  const native = {noValidate: false};
  const note = {role: 'note'};
  const chooseType = () => 'password';
  return <main>
    <pre aria-label="Source example">{example + '\n' + template}</pre>
    <form aria-label="Application form" onSubmit={event => {
      event.preventDefault(); setSaved('Application validation ran');
    }}>
      <input aria-label="Secret" type="password" required />
      <input aria-label="Revealable" type={shown ? 'text' : 'password'} />
      <button type="button" onClick={() => setShown(!shown)}>Toggle visibility</button>
      <button>Save</button><output aria-label="Result">{saved}</output>
    </form>
    <form aria-label="Native form" noValidate={false} />
    <form aria-label="Spread form" {...native} />
    <input aria-label="Unrelated attribute" title="role=note" type="password" />
    <input aria-label="Explicit role" role="note" type="password" />
    <input aria-label="Spread role" {...note} type="password" />
    <input aria-label="Later props" type="password" {...checkbox} />
    <input aria-label="Earlier props" {...checkbox} type="password" />
    <input aria-label="Mixed control" type={shown ? 'checkbox' : 'password'} />
    <input aria-label="Suggested text" type={shown ? 'text' : 'password'} list="choices" />
    <datalist id="choices"><option value="Parcel" /></datalist>
    <input aria-label="Unknown type" type={chooseType()} />
  </main>;
}
