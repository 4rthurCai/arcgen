// Compare direct child text from the same map parameter. A property used to
// construct a URL, key or accessible name does not make its displayed text a link.
module.exports = function collectRows(ts, file, elements, checker, routerLinks, pairs, candidates, filename) {
  const wanted = new Set(pairs.flat(2));
  const containers = new Set(['li', 'tr', 'article', 'div']);
  const plain = new Set([...containers, 'span', 'td', 'th', 'p', 'b', 'strong', 'small', 'em', 'code',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6']);
  const tag = node => node.openingElement.tagName;
  const fields = node => node.openingElement.attributes.properties;
  const structural = new Set(['region', 'list', 'listitem', 'article', 'group', 'row', 'cell', 'table', 'rowgroup']);
  const uncertain = node => fields(node).some(p => ts.isJsxSpreadAttribute(p) ||
    /^(?:on[A-Z]|hidden$|aria-hidden$|inert$|ref$|tabIndex$)/.test(p.name.text) ||
    (p.name.text === 'role' && !structural.has(p.initializer?.text)));

  function mapItem(node) {
    while (ts.isParenthesizedExpression(node.parent)) node = node.parent;
    if (ts.isReturnStatement(node.parent) && ts.isBlock(node.parent.parent)) {
      const block = node.parent.parent;
      if (block.statements.at(-1) !== node.parent ||
          !block.statements.slice(0, -1).every(ts.isVariableStatement)) return;
      node = block;
    }
    const fn = node.parent;
    if (!ts.isArrowFunction(fn) || fn.body !== node) return;
    const map = fn.parent;
    if (!ts.isCallExpression(map) || map.arguments[0] !== fn ||
        !ts.isPropertyAccessExpression(map.expression) || map.expression.name.text !== 'map') return;
    const item = fn.parameters[0];
    if (item && ts.isIdentifier(item.name)) return item;
  }

  function isLink(node) {
    const name = tag(node);
    if (!ts.isIdentifier(name)) return false;
    const binding = routerLinks.get(name.text);
    if (name.text !== 'a' && (!binding || binding.isTypeOnly || binding.parent.parent.isTypeOnly ||
        checker().getSymbolAtLocation(name)?.declarations?.[0] !== binding)) return false;
    const attributes = fields(node);
    const attr = attributes.findLast(p => p.name.text === 'href') ||
      (name.text !== 'a' && attributes.findLast(p => p.name.text === 'to'));
    if (!attr?.initializer) return false;
    if (ts.isStringLiteral(attr.initializer)) return true;
    let value = attr.initializer.expression;
    while (value && (ts.isParenthesizedExpression(value) || ts.isAsExpression(value) ||
        ts.isSatisfiesExpression(value) || ts.isNonNullExpression(value))) value = value.expression;
    return value && value.kind !== ts.SyntaxKind.NullKeyword && value.kind !== ts.SyntaxKind.FalseKeyword &&
      value.kind !== ts.SyntaxKind.TrueKeyword &&
      !ts.isVoidExpression(value) && !(ts.isIdentifier(value) && value.text === 'undefined');
  }

  for (const row of elements) {
    if (!ts.isJsxElement(row) || !containers.has(tag(row).text)) continue;
    const item = mapItem(row);
    if (!item) continue;
    const delegated = ts.findAncestor(row.parent, p => ts.isJsxElement(p) &&
      (uncertain(p) || isLink(p) || tag(p).text === 'button'));
    const found = new Map();
    function collect(node, linked) {
      if (linked === null || uncertain(node)) linked = null;
      else if (isLink(node)) linked = true;
      else if (!ts.isIdentifier(tag(node)) || !plain.has(tag(node).text)) linked = null;
      for (const child of node.children) {
        if (ts.isJsxElement(child)) collect(child, linked);
        const value = ts.isJsxExpression(child) && child.expression;
        if (!value || !ts.isPropertyAccessExpression(value) || !ts.isIdentifier(value.expression)) continue;
        const key = value.name.text.toLowerCase();
        if (!wanted.has(key) || checker().getSymbolAtLocation(value.expression)?.valueDeclaration !== item) continue;
        found.set(key, found.has(key) ? null : {linked, name:value.name.text,
          line:file.getLineAndCharacterOfPosition(value.getStart(file)).line + 1});
      }
    }
    collect(row, delegated ? null : false);
    for (const [pair, labels] of pairs) {
      if (!pair.every(key => found.has(key))) continue;
      // Rank before checking interactivity. Otherwise fixing a list would
      // transfer its advice to a summary that shares just the same two fields.
      // A matching item noun only breaks a tie on additional displayed fields.
      const support = 2 * labels.filter(label => found.has(label)).length +
        Number(labels.includes(item.name.text.toLowerCase()));
      const before = candidates.get(pair);
      if (before && before.support > support) continue;
      const candidate = {support};
      candidates.set(pair, candidate);
      if (before?.support === support) continue; // Ambiguous owner.
      const [a, b] = pair.map(key => found.get(key));
      if (!a || !b || a.linked === null || b.linked === null || a.linked === b.linked) continue;
      const [text, link] = a.linked ? [b, a] : [a, b];
      candidate.finding = {file:filename, pair, plain:text.name, plainLine:text.line, linked:link.name, linkLine:link.line};
    }
  }
};
