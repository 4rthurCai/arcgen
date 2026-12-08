import {useState} from 'react';
import {createRoot} from 'react-dom/client';
import {flushSync} from 'react-dom';

function App() {
  const [flag, setFlag] = useState<boolean | number>(false);
  const [detail, setDetail] = useState<React.ReactNode>('');
  const [count, setCount] = useState(0);
  return <main>
    <button onClick={() => setFlag(previous => previous === false ? true : previous === true ? 0 : false)}>Cycle</button>
    <output aria-label="Trailing decoration"><span>Parcel-7</span>
      {flag && <button aria-label="Details" onClick={() => setDetail(<p><span>North</span>
        <span>Dock</span></p>)}><svg><path d="M0 0"/></svg></button>}
    </output>
    <output aria-label="Detail result">{detail}</output>
    <output aria-label="Leading decoration">{flag && <button aria-label="Leading icon"><svg/></button>}
      <span>Dock</span></output>
    <output aria-label="Middle decoration"><span>North</span>
      {flag && <button aria-label="Middle icon"><svg/></button>}
      <span>Dock</span></output>
    <output aria-label="Words"><span>North</span>
      <span>Dock</span></output>
    <output aria-label="Explicit space"><span>North</span>{' '}
      {flag && <button aria-label="Explicit icon"><svg/></button>}</output>
    <output aria-label="Scalar values">{'A' + ''}
      {flag && null}
      {'B' + ''}</output>
    <output aria-label="Static icon"><span>Parcel-7</span>
      <button aria-label="Static details"><svg/></button></output>
    <output aria-label="Ref text"><span>North</span>
      <span ref={node => {if (node) node.textContent = 'Dock';}}/></output>
    <output aria-label="Editable text"><span>North</span>
      <span contentEditable role="textbox" aria-label="Editable word"
        style={{display:'inline-block', minWidth:60, minHeight:20}}/></output>
    <div><input aria-label="Draft" defaultValue="Keep draft"/>
      {flag && <button aria-label="Counter" onClick={() => setCount(value => value + 1)}><svg/></button>}
      <input aria-label="Other draft" defaultValue="Other"/></div>
    <output aria-label="Count">{count}</output>
  </main>;
}

createRoot(document.getElementById('root')!).render(<App/>);

function Keyed({flip, show = true}: {flip: boolean; show?: boolean}) {
  const first = flip ? 'b' : 'a', second = flip ? 'a' : 'b';
  return <section><span>Controls</span>
    {show && <button key={first} data-record={first}><svg/></button>}
    <button key={second} data-record={second}>{second}</button></section>;
}

function Alternative({flip, show = true}: {flip: boolean; show?: boolean}) {
  return flip ? <section><span>Controls</span>
    <button data-record="a"><svg/></button><button data-record="b">Done</button></section>
    : <section><span>Controls</span>
      {show && <button data-record="a"><svg/></button>}<button data-record="b">Done</button></section>;
}

const keyed = createRoot(document.getElementById('keyed')!);
const alternative = createRoot(document.getElementById('alternative')!);
(window as any).paintSpacingControls = (flip: boolean) => flushSync(() => {
  keyed.render(<Keyed flip={flip}/>);
  alternative.render(<Alternative flip={flip}/>);
});
