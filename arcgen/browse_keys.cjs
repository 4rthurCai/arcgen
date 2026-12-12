// Observe trusted event routing without changing the app's handlers or clipboard contents.
async function pressKey(page, key) {
  const parts = key.split('+'), name = parts.at(-1);
  const modified = /^[a-z]$/i.test(name) &&
    parts.some(part => ['Control', 'Meta', 'ControlOrMeta', 'Alt'].includes(part));
  const clipboard = modified && parts.some(part => ['Control', 'Meta', 'ControlOrMeta'].includes(part))
    ? ({c: 'copy', x: 'cut', v: 'paste'})[name.toLowerCase()] : undefined;
  if (!modified && !['Enter', 'Space', 'Tab', 'Escape', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(name))
    return page.keyboard.press(key);
  const observation = await page.evaluateHandle(({expected, clipboard, modified}) => {
    let seen, before, chord;
    const nativeEvents = [];
    function describe(element) {
      if (!(element instanceof Element)) return '';
      const rawRole = element.getAttribute('role');
      const role = /^(button|link|option|menuitem(?:checkbox|radio)?|tab|radio|checkbox|switch|textbox|searchbox|combobox|grid|gridcell|treeitem|listbox|slider|spinbutton)$/.test(rawRole)
        ? rawRole : rawRole ? 'other' : '';
      const tag = element.localName.includes('-') ? 'custom-element' : element.localName.slice(0, 24);
      const expanded = element.getAttribute('aria-expanded');
      return tag + (role ? '[role=' + role + ']' : '') +
        (expanded === 'true' || expanded === 'false' ? '[expanded=' + expanded + ']' : '');
    }
    function listen(event) {
      if (event.isTrusted && (modified ? event.key.toLowerCase() === expected.toLowerCase() : event.key === expected)) {
        seen = event;
        const target = event.composedPath()[0];
        before = describe(target);
        if (modified) chord = {
          modifiers: ['Control', 'Meta', 'Alt', 'Shift'].filter(key => event.getModifierState(key)),
          contentEditable: target?.isContentEditable === true,
          composing: event.isComposing,
          repeat: event.repeat,
        };
      }
    }
    function native(event) {
      if (!seen || !event.isTrusted || nativeEvents.length >= 4) return;
      // Capture format categories at observation time. Custom type names may contain data.
      const formats = [...new Set(Array.from(event.clipboardData?.types || [], type =>
        ['text/plain', 'text/html', 'Files'].includes(type) ? type : 'other'))].slice(0, 4);
      nativeEvents.push({event, formats});
    }
    window.addEventListener('keydown', listen, true);
    if (clipboard) for (const type of ['copy', 'cut', 'paste']) window.addEventListener(type, native, true);
    return () => {
      window.removeEventListener('keydown', listen, true);
      if (clipboard) for (const type of ['copy', 'cut', 'paste']) window.removeEventListener(type, native, true);
      if (seen) return {before, after:describe(document.activeElement), prevented:seen.defaultPrevented,
        ...(chord ? {chord} : {}),
        ...(clipboard ? {clipboard: {action:clipboard, events:nativeEvents.map(({event, formats}) =>
          ({type:event.type, prevented:event.defaultPrevented, formats}))}} : {})};
    };
  }, {expected: name === 'Space' ? ' ' : name, clipboard, modified}).catch(() => null);
  let sample;
  try {
    await page.keyboard.press(key);
  } finally {
    if (observation) {
      // A real navigation can replace the document and dispose its listener and handle.
      sample = await observation.evaluate(finish => finish()).catch(() => null);
      await observation.dispose().catch(() => {});
    }
  }
  return sample;
}
module.exports = {pressKey};
