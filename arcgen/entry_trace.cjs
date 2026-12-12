// Passive observation of one primary-page journey. Do not issue DOM queries,
// retain URLs or input values, or award credit for a path.
function traceEntry(page, origin, names, emit) {
  if (!origin || !names?.length) return;
  const patterns = names.map(name => ['link', 'heading'].map(role =>
    String(page.getByRole(role, {name, exact:true}))));
  let first, priorLinks = 0, search = false, pending, done = false, version = 0, rootHints, epoch = 0;
  const location = () => {
    let url;
    try { url = new URL(page.url()); } catch { return; }
    if (url.origin !== origin) return;
    return {root:url.href === url.origin + '/', href:url.href};
  };
  const moved = frame => {
    if (frame !== page.mainFrame()) return;
    version++;
    if (!location()) done = true;
  };
  page.on('framenavigated', moved);
  function matches(locator, role) {
    // Compare public Playwright spellings from the same version. Scopes are
    // allowed, but a positional filter or a partial name isn't exact evidence.
    const value = String(locator);
    return patterns.findIndex(pair => value === pair[role] || value.endsWith('.' + pair[role]));
  }
  function opening() {
    if (done || first || !location()?.root) return;
    rootHints = undefined;
    const at = version;
    return {titles:names, record(hints) {
      if (at === version && location()?.root) rootHints = {at, hints};
    }};
  }
  function reset() {
    // A new explicit visit may be unrelated to the previous search.
    first = pending = rootHints = undefined;
    priorLinks = 0;
    search = false;
    epoch++;
  }
  const navigation = new Map();
  for (const method of ['goto', 'reload', 'goBack', 'goForward']) {
    const original = page[method];
    const visit = function (...args) { reset(); return original.apply(this, args); };
    navigation.set(method, {original, visit});
    page[method] = visit;
  }
  function begin(locator, action) {
    if (done) return;
    pending = undefined;
    const start = location();
    if (!start) return;
    const click = action === 'click' || action === 'tap';
    const label = click ? matches(locator, 0) : -1;
    const target = String(locator).split('.getByRole(').at(-1);
    const role = /^(?:getByRole\()?['"](link|searchbox)['"](?:, \{[^\n]*\})?\)$/.exec(target)?.[1];
    const kind = label >= 0 ? 'target' : click && role === 'link' ? 'link'
      : action === 'fill' && role === 'searchbox' ? 'search' : 'other';
    const startVersion = version, visit = epoch;
    return () => {
      if (done || visit !== epoch || !location()) return;
      first ??= {kind, label, root:start.root, hints:rootHints?.at === startVersion ? rootHints.hints : undefined};
      if (kind === 'target') pending = {start, startVersion, label, earlier:priorLinks};
      if (kind === 'link' || kind === 'target') priorLinks = Math.min(4, priorLinks + 1);
      if (kind === 'search') search = true;
    };
  }
  function visible(locator) {
    if (done || !pending || matches(locator, 1) !== pending.label) return;
    const {start, startVersion, label} = pending;
    const end = location();
    if (!end || version !== startVersion + 1 || end.href === start.href) return;
    done = true;
    const kind = first.kind === 'target' && first.label !== label ? 'link' : first.kind;
    emit({first:kind, startRoot:first.root, clickRoot:start.root, search, priorLinks:pending.earlier,
      hints:first.hints?.[label]});
  }
  return {begin, visible, opening, interrupt() { pending = undefined; },
    stop() {
      page.off('framenavigated', moved);
      for (const [method, {original, visit}] of navigation)
        if (page[method] === visit) page[method] = original;
    }};
}

module.exports = {traceEntry};
