const { chromium } = require(require.resolve('playwright', { paths: [process.argv[2]] }));
const assert = require('node:assert/strict');
// A real secure-context page fulfilled locally: no model, app seed or benchmark fixture.
const origin = 'http://127.0.0.1:57719';
const fixture = `<button id="source">Sample card</button><button id="target">Paste destination</button>
<button id="undo">Undo</button><button id="menu">Paste from menu</button><textarea id="editor"></textarea>
<div id="rich" contenteditable><span>Draft</span></div>`;
function instrument(mode) {
  const data = { source: { text: 'Parcel 27', priority: 7 }, target: { text: 'Older delivery', priority: 2 } };
  const history = [];
  const log = [];
  let clip = null;
  const state = () => JSON.parse(JSON.stringify({data, edits:history.length, log}));
  window.report = state;
  const change = (card, cut) => {
    history.push(structuredClone(data));
    data.target = structuredClone(card);
    if (cut) data.source = null;
  };
  document.querySelector('#undo').onclick = () => Object.assign(data, history.pop());
  document.querySelector('#menu').onclick = async () => {
    const text = await navigator.clipboard.readText();
    change({text,priority:null},false);
  };
  document.addEventListener('keydown', e => {
    if (!e.ctrlKey && !e.metaKey) return;
    const key = e.key.toLowerCase();
    if (e.target.id === 'source' && (key === 'c' || key === 'x')) {
      clip = { mode: key, card: structuredClone(data.source) };
    }
    if (key !== 'v' || e.target.id !== 'target') return;
    log.push(['keydown',e.ctrlKey,e.metaKey,e.isTrusted]);
    if (mode === 'dual' && clip) change(clip.card, clip.mode === 'x');
  });
  for (const name of ['copy','cut']) document.addEventListener(name,e => {
    if (e.target.id !== 'source' || !clip) return;
    e.preventDefault();
    e.clipboardData.setData('text/plain',clip.card.text);
    const marker = document.createElement('span');
    marker.dataset.parcel = JSON.stringify(clip);
    marker.textContent = clip.card.text;
    e.clipboardData.setData('text/html',marker.outerHTML);
  });
  document.addEventListener('paste',e => {
    log.push(['paste',e.target.id,e.isTrusted]);
    if (e.target.id !== 'target') return;
    e.preventDefault();
    const text = e.clipboardData.getData('text/plain');
    const html = new DOMParser().parseFromString(e.clipboardData.getData('text/html'),'text/html');
    const typed = html.querySelector('[data-parcel]')?.dataset.parcel;
    if (mode === 'single' && typed) {
      const item=JSON.parse(typed);
      change(item.card,item.mode === 'x');
    } else {
      change({text,priority:null},false);
    }
  });
}
(async () => {
 const browser=await chromium.launch();
 try{
  const context=await browser.newContext({permissions:['clipboard-read','clipboard-write']});
  await context.route(origin+'/**',r=>r.fulfill({contentType:'text/html',body:fixture}));
  const page=await context.newPage();
  const init=async mode=>{await page.goto(origin);await page.evaluate(instrument,mode)};
  const observations=[];
  for(const key of ['Control+V','Control+v','ControlOrMeta+V','ControlOrMeta+v']) {
   await init('single');
   await page.evaluate(()=>navigator.clipboard.writeText('Known marker'));
   await page.locator('#target').focus();
   await page.keyboard.press(key);
   const row = {key,...await page.evaluate(()=>window.report())};
   assert.equal(row.log.filter(item=>item[0]==='paste').length,
     process.platform==='darwin' && key.startsWith('Control+') ? 0 : 1);
   assert(row.log.every(item=>item.at(-1)===true), 'clipboard actions must come from trusted keyboard events');
   observations.push(row);
  }
  console.log(JSON.stringify({platform:process.platform,chromium:browser.version(),keys:observations.map(({key,log,edits})=>({key,log,edits}))}));
  for(const mode of ['dual','single'])for(const operation of ['c','x'])for(const external of [false,'different','same']){
   await init(mode);
   await page.locator('#source').focus();
   await page.keyboard.press('ControlOrMeta+'+operation);
   assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),'Parcel 27');
   const externalText = external==='same'?'Parcel 27':'Outside dispatch';
   if(external) await page.evaluate(text=>navigator.clipboard.writeText(text),externalText);
   await page.locator('#target').focus();
   await page.keyboard.press('ControlOrMeta+v');
   const after=await page.evaluate(()=>window.report());
   await page.locator('#undo').click();
   const undone=await page.evaluate(()=>window.report());
   const initial = {source:{text:'Parcel 27',priority:7},target:{text:'Older delivery',priority:2}};
   if (mode==='single') {
    assert.equal(after.edits,1);
    assert.deepEqual(after.data.target,external?{text:externalText,priority:null}:initial.source);
    assert.deepEqual(after.data.source,!external && operation==='x'?null:initial.source);
    assert.deepEqual(undone.data,initial);
    assert.equal(undone.edits,0);
   } else {
    assert.equal(after.edits,2);
    assert.equal(after.data.target.priority,null);
    assert.notDeepEqual(undone.data,initial);
    assert.equal(undone.edits,1);
   }
   console.log(JSON.stringify({mode,operation,external,after,undone}));
  }
  await init('single');
  await page.evaluate(()=>navigator.clipboard.writeText('Editable text'));
  await page.locator('#editor').focus(); await page.keyboard.press('ControlOrMeta+v');
  const editor=await page.locator('#editor').inputValue(), report=await page.evaluate(()=>window.report());
  assert.equal(editor,'Editable text');
  assert.equal(report.edits,0);
  console.log(JSON.stringify({nativeEditor:editor,...report}));
  await page.locator('#rich').focus();
  await page.keyboard.press('ControlOrMeta+a'); await page.keyboard.press('ControlOrMeta+v');
  assert.equal(await page.locator('#rich').textContent(),'Editable text');
  assert.equal((await page.evaluate(()=>window.report())).edits,0);
  console.log(JSON.stringify({contentEditable:true}));
  for(const text of ['Outside dispatch','Parcel 27']) {
   await init('single');
   await page.locator('#source').focus(); await page.keyboard.press('ControlOrMeta+x');
   await page.evaluate(text=>navigator.clipboard.writeText(text),text);
   await page.locator('#menu').click();
   await page.waitForFunction(()=>window.report().edits===1);
   const row=await page.evaluate(()=>window.report());
   assert.deepEqual(row.data,{source:{text:'Parcel 27',priority:7},target:{text,priority:null}});
   await page.locator('#undo').click();
   assert.deepEqual((await page.evaluate(()=>window.report())).data,
     {source:{text:'Parcel 27',priority:7},target:{text:'Older delivery',priority:2}});
   console.log(JSON.stringify({menu:text,edits:row.edits}));
  }
  await context.close();
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
