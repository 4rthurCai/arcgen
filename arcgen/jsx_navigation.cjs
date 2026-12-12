// An early return can select a different set of actions. Static evidence
// cannot decide which destinations are available to a particular visitor.
const path = require('node:path');

module.exports = function navigationReview(ts, root) {
  const local = new Set(), exported = new Set(), guards = [], paths = new Set();
  const key = (file, name) => file + '#' + name;
  const unwrap = expression => {
    while (expression && ts.isParenthesizedExpression(expression)) expression = expression.expression;
    return expression;
  };
  // A direct control returned by one guard, with a different return below it.
  // Do not interpret the condition or follow nested callbacks and JSX wrappers.
  function conditionalAction(node) {
    let value = node;
    while (ts.isParenthesizedExpression(value.parent)) value = value.parent;
    const ret = value.parent;
    if (!ts.isReturnStatement(ret)) return false;
    const branch = ts.isBlock(ret.parent) && ret.parent.statements.length === 1 ? ret.parent : ret;
    const guard = branch.parent;
    if (!ts.isIfStatement(guard) || guard.thenStatement !== branch || guard.elseStatement) return false;
    const block = guard.parent;
    return ts.isBlock(block) && ts.isFunctionDeclaration(block.parent) &&
      ts.isSourceFile(block.parent.parent) && /^[A-Z]/.test(block.parent.name?.text || '') &&
      block.statements.some(s => s.pos > guard.pos && ts.isReturnStatement(s) && s.expression);
  }
  // Only follow direct JSX children. A nested callback, conditional branch,
  // JSX prop or deferred render function can have a different owner.
  function tags(expression, visit) {
    const node = unwrap(expression);
    if (!node) return;
    if (ts.isJsxElement(node)) visit(node.openingElement.tagName);
    if (ts.isJsxSelfClosingElement(node)) visit(node.tagName);
    if (ts.isJsxElement(node) || ts.isJsxFragment(node))
      for (const child of node.children) tags(child, visit);
  }
  function target(file, tag, checker) {
    const declarations = checker().getSymbolAtLocation(tag)?.declarations;
    if (declarations?.length !== 1) return;
    const binding = declarations[0];
    if (ts.isFunctionDeclaration(binding) && binding.parent === file)
      return {index: local, key: key(file.fileName, tag.text)};
    if (!ts.isImportSpecifier(binding) || binding.isTypeOnly || binding.parent.parent.isTypeOnly) return;
    const specifier = binding.parent.parent.parent.moduleSpecifier;
    if (!ts.isStringLiteral(specifier) || !/^\.{1,2}\//.test(specifier.text)) return;
    const base = path.resolve(path.dirname(file.fileName), specifier.text);
    if (!base.startsWith(path.join(root, 'frontend/src') + path.sep)) return;
    const ext = path.extname(base);
    if (ext && ext !== '.tsx') return;
    return {index: exported, implicit: !ext && base,
      key: key(ext ? base : base + '.tsx', (binding.propertyName || binding.name).text)};
  }
  function inspect(file, checker) {
    if (file.parseDiagnostics.length) return;
    for (const fn of file.statements) {
      if (!ts.isFunctionDeclaration(fn) || !fn.name || !fn.body) continue;
      let pending;
      for (const statement of fn.body.statements) {
        if (ts.isIfStatement(statement) && !statement.elseStatement && ts.isReturnStatement(statement.thenStatement)) {
          const fallback = unwrap(statement.thenStatement.expression);
          if (fallback && ts.isJsxSelfClosingElement(fallback) && ts.isIdentifier(fallback.tagName) &&
              /^(Loading|Spinner|Skeleton|LoadingIndicator)$/.test(fallback.tagName.text))
            pending = {statement, name: fallback.tagName.text};
        }
        if (!ts.isReturnStatement(statement)) continue;
        tags(statement.expression, tag => {
          if (!ts.isIdentifier(tag)) return;
          if (tag.text === 'nav') {
            const id = key(file.fileName, fn.name.text);
            local.add(id);
            if (fn.modifiers?.some(m => m.kind === ts.SyntaxKind.ExportKeyword) &&
                !fn.modifiers.some(m => m.kind === ts.SyntaxKind.DefaultKeyword)) exported.add(id);
          }
          if (!pending || (tag.text !== 'nav' && !/^[A-Z]/.test(tag.text))) return;
          const resolved = tag.text === 'nav' ? null : target(file, tag, checker);
          if (tag.text !== 'nav' && !resolved) return;
          const line = node => file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1;
          const relative = path.relative(root, file.fileName);
          guards.push({resolved, id: [relative, fn.name.text, tag.text].join('|'),
            location: relative + ':' + line(pending.statement) + ' and :' + line(tag),
            fallback: pending.name, name: tag.text});
        });
        break;
      }
    }
  }
  function findings() {
    const seen = new Set(), notes = [];
    for (const {resolved, id, location, fallback, name} of guards) {
      if (resolved && !resolved.index.has(resolved.key)) continue;
      if (resolved?.implicit && ['', '.mjs', '.js', '.mts', '.ts', '.jsx'].some(ext =>
        paths.has(resolved.implicit + ext))) continue;
      const target = resolved?.key || id;
      if (seen.has(target)) continue;
      seen.add(target);
      notes.push({id, note: location + ' can return <' + fallback + '> before navigation in <' + name + '>'});
      if (notes.length === 8) break;
    }
    return notes;
  }
  return {inspect, findings, paths, conditionalAction};
};
