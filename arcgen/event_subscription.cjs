// Evidence only: a mount-scoped listener mixes render-assigned refs and captured props.
// Whether the owner changes without remounting, or wants a snapshot, needs runtime/source review.
module.exports = function eventSubscription(ts, source, checker) {
  const hooks = new Map(), namespaces = new Set();
  const symbol = node => node && checker.getSymbolAtLocation(node);
  const unwrap = node => {
    while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
      || ts.isNonNullExpression(node) || ts.isSatisfiesExpression(node))) node = node.expression;
    return node;
  };
  const visit = (node, action) => { action(node); ts.forEachChild(node, child => visit(child, action)); };
  const owner = node => ts.findAncestor(node.parent, ts.isFunctionLike);
  for (const node of source.statements) {
    if (!ts.isImportDeclaration(node) || node.moduleSpecifier.text !== 'react') continue;
    const clause = node.importClause;
    if (!clause || clause.isTypeOnly) continue;
    if (clause.name) namespaces.add(symbol(clause.name));
    const bindings = clause.namedBindings;
    if (bindings && ts.isNamespaceImport(bindings)) namespaces.add(symbol(bindings.name));
    if (bindings && ts.isNamedImports(bindings)) for (const item of bindings.elements) {
      if (!item.isTypeOnly) hooks.set(symbol(item.name), (item.propertyName || item.name).text);
    }
  }
  const hook = (node, name) => ts.isIdentifier(node) ? hooks.get(symbol(node)) === name
    : ts.isPropertyAccessExpression(node) && node.name.text === name && namespaces.has(symbol(node.expression));
  const currentRef = node => ts.isPropertyAccessExpression(node) && node.name.text === 'current'
    && ts.isIdentifier(node.expression) ? symbol(node.expression) : undefined;
  const nativeTarget = node => ts.isIdentifier(node) && ['window', 'document'].includes(node.text)
    && symbol(node)?.declarations?.some(d => d.getSourceFile().isDeclarationFile
      && /[/\\]typescript[/\\]lib[/\\]lib\.dom\.d\.ts$/.test(d.getSourceFile().fileName));
  const findings = [];
  visit(source, call => {
    if (!ts.isCallExpression(call) || !hook(unwrap(call.expression), 'useEffect')) return;
    const deps = unwrap(call.arguments[1]), effect = unwrap(call.arguments[0]), component = owner(call);
    if (!deps || !ts.isArrayLiteralExpression(deps) || deps.elements.length || !effect
      || !(ts.isArrowFunction(effect) || ts.isFunctionExpression(effect)) || !component?.body) return;
    const props = new Set(), callbacks = new Set(), refs = new Set(), refreshed = new Set();
    const fields = new Set(), initial = new Map(), assigned = new Map();
    for (const param of component.parameters) {
      if (ts.isIdentifier(param.name)) props.add(symbol(param.name));
      if (ts.isObjectBindingPattern(param.name)) for (const part of param.name.elements)
        if (ts.isIdentifier(part.name) && !part.dotDotDotToken) callbacks.add(symbol(part.name));
    }
    for (const field of callbacks) fields.add(field);
    visit(component.body, node => {
      if (owner(node) !== component) return;
      if (ts.isVariableDeclaration(node)) {
        const init = unwrap(node.initializer);
        if (ts.isObjectBindingPattern(node.name) && init && ts.isIdentifier(init) && props.has(symbol(init))
          && (node.parent.flags & ts.NodeFlags.Const)) {
          for (const part of node.name.elements)
            if (ts.isIdentifier(part.name) && !part.dotDotDotToken) fields.add(symbol(part.name));
        }
        if (ts.isIdentifier(node.name) && init && ts.isCallExpression(init) && hook(unwrap(init.expression), 'useRef')) {
          const ref = symbol(node.name), value = unwrap(init.arguments[0]);
          refs.add(ref);
          if (value && ts.isIdentifier(value)) initial.set(ref, symbol(value));
        }
      }
      if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken) {
        const ref = currentRef(unwrap(node.left));
        if (ref) {
          refreshed.add(ref);
          const value = unwrap(node.right);
          assigned.set(ref, !assigned.has(ref) && ts.isIdentifier(value) ? symbol(value) : undefined);
        }
      }
    });
    const liveRefs = new Set([...refs].filter(ref => refreshed.has(ref)));
    const mirrors = new Map();
    for (const [ref, value] of initial) {
      if (value && fields.has(value) && assigned.get(ref) === value) mirrors.set(value, ref);
    }
    visit(effect.body, registration => {
      if (owner(registration) !== effect || !ts.isCallExpression(registration)) return;
      const access = unwrap(registration.expression);
      if (!ts.isPropertyAccessExpression(access) || access.name.text !== 'addEventListener'
        || !nativeTarget(unwrap(access.expression))) return;
      let handler = unwrap(registration.arguments[1]);
      if (handler && ts.isIdentifier(handler)) {
        const declaration = symbol(handler)?.valueDeclaration;
        handler = declaration && ts.isVariableDeclaration(declaration) ? unwrap(declaration.initializer) : declaration;
      }
      if (!handler || !(ts.isArrowFunction(handler) || ts.isFunctionExpression(handler)
        || ts.isFunctionDeclaration(handler)) || owner(handler) !== effect || !handler.body) return;
      const label = registration.arguments[0]?.getText(source).slice(0, 80) || 'event';
      const scope = component.name?.getText(source) || (ts.isVariableDeclaration(component.parent)
        ? component.parent.name.getText(source) : 'anonymous');
      if (ts.isStringLiteralLike(registration.arguments[0]) && registration.arguments[0].text === 'paste') {
        const branch = require('./event_clipboard.cjs')(ts, handler, {symbol, visit, unwrap, checker, refs});
        if (branch) {
          const condition = branch.guard.expression.getText(source).slice(0, 72);
          findings.push({key: [scope, 'paste', condition, branch.value].join('|'),
            line: source.getLineAndCharacterOfPosition(branch.guard.getStart(source)).line + 1,
            message: 'Paste branch ' + condition + ' contains preventDefault and an early return without a direct ' +
              'read of ' + branch.value + '. If this is a copy buffer, check the required paste source and ' +
              'target after clipboard replacement. Intentional input guards can be valid.'});
        }
      }
      if (!liveRefs.size) return;
      const reads = new Set(), captures = new Set(), methods = new Set();
      visit(handler.body, node => {
        // Do not infer execution of unused nested functions or cleanup callbacks.
        if (owner(node) !== handler) return;
        const ref = currentRef(node);
        if (liveRefs.has(ref) && !(ts.isBinaryExpression(node.parent) && node.parent.left === node
          && node.parent.operatorToken.kind === ts.SyntaxKind.EqualsToken)) reads.add(ref.getName());
        if (!ts.isCallExpression(node)) return;
        const fn = unwrap(node.expression);
        if (ts.isIdentifier(fn) && callbacks.has(symbol(fn))) captures.add(fn.text);
        if (ts.isPropertyAccessExpression(fn) && ts.isIdentifier(fn.expression)
          && props.has(symbol(fn.expression))) captures.add(fn.getText(source));
        if (ts.isPropertyAccessExpression(fn) && ts.isIdentifier(fn.expression)) {
          const mirror = mirrors.get(symbol(fn.expression));
          if (mirror) methods.add(fn.expression.text + '.' + fn.name.text + ' (mirror ' + mirror.getName() + ')');
        }
      });
      if (!reads.size || !(captures.size || methods.size)) return;
      const uses = [captures.size && 'prop callback(s) ' + [...captures].sort().join(', '),
        methods.size && 'prop method(s) ' + [...methods].sort().join(', ')].filter(Boolean).join(' and ');
      const refNames = [...reads].sort().join(', ');
      findings.push({key: [scope, label, uses, refNames].join('|'),
        line: source.getLineAndCharacterOfPosition(registration.getStart(source)).line + 1,
        message: 'Listener ' + label + ' subscribes once and reads ref(s) with render-body assignments: ' + refNames
          + ', but calls captured ' + uses + '. If the active record changes '
          + 'without remounting, verify the event reads and writes the intended values. Updated refs, '
          + 'resubscription and record-keyed remounts are valid; intentional initial snapshots may also be valid. '
          + 'This is advisory evidence, not a proven stale write.'});
    });
  });
  return findings;
};
