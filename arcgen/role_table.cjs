// File-local evidence for a role lookup compared with a threshold in the same table.
// No eligibility is inferred, and no generated source is executed.
module.exports = (ts, source, editKeys = false) => {
  const options = {noLib: true, noResolve: true};
  const host = ts.createCompilerHost(options);
  host.getSourceFile = name => name === source.fileName ? source : undefined;
  const checker = ts.createProgram([source.fileName], options, host).getTypeChecker();
  const binding = n => ts.isIdentifier(n) ? (ts.isShorthandPropertyAssignment(n.parent) && n.parent.name === n
    ? checker.getShorthandAssignmentValueSymbol(n.parent) : checker.getSymbolAtLocation(n))?.valueDeclaration : undefined;
  const unwrap = n => {
    while (ts.isParenthesizedExpression(n) || ts.isAsExpression(n) || ts.isNonNullExpression(n)
        || ts.isSatisfiesExpression(n)) n = n.expression;
    return n;
  };
  const owner = n => ts.findAncestor(n.parent, ts.isFunctionLike);
  const isConst = d => d && ts.isVariableDeclaration(d) && ts.isIdentifier(d.name)
    && d.initializer && (d.parent.flags & ts.NodeFlags.Const);
  const zero = n => ts.isNumericLiteral(unwrap(n)) && Number(unwrap(n).text) === 0;
  const role = n => ts.isIdentifier(n) && /role$/i.test(n.text)
    || ts.isPropertyAccessExpression(n) && /role$/i.test(n.name.text);
  const name = n => ts.isIdentifier(n) || ts.isStringLiteralLike(n) ? n.text : null;
  const references = new Map(), tables = new Map();
  function collect(n) {
    if (ts.isIdentifier(n)) {
      const d = binding(n);
      if (d && n !== d.name) {
        if (!references.has(d)) references.set(d, []);
        references.get(d).push(n);
      }
    }
    ts.forEachChild(n, collect);
  }
  collect(source);
  function written(n) {
    let p = n.parent;
    while (p && (ts.isParenthesizedExpression(p) || ts.isAsExpression(p) || ts.isNonNullExpression(p)
        || ts.isSatisfiesExpression(p) || ts.isPropertyAssignment(p) || ts.isShorthandPropertyAssignment(p)
        || ts.isArrayLiteralExpression(p) || ts.isObjectLiteralExpression(p)
        || ts.isSpreadElement(p) || ts.isSpreadAssignment(p))) { n = p; p = p.parent; }
    return p && ((ts.isBinaryExpression(p) && p.left === n
      && p.operatorToken.kind >= ts.SyntaxKind.FirstAssignment && p.operatorToken.kind <= ts.SyntaxKind.LastAssignment)
      || ts.isDeleteExpression(p) || (ts.isPrefixUnaryExpression(p) || ts.isPostfixUnaryExpression(p))
        && [ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(p.operator)
      || (ts.isForInStatement(p) || ts.isForOfStatement(p)) && p.initializer === n);
  }
  function table(id) {
    const d = binding(id);
    if (!isConst(d)) return null;
    if (tables.has(d)) return tables.get(d);
    tables.set(d, null);
    const value = unwrap(d.initializer);
    if (!ts.isObjectLiteralExpression(value) || value.properties.length < 2) return null;
    const keys = new Set();
    for (const p of value.properties) {
      if (!ts.isPropertyAssignment(p) || name(p.name) === null || name(p.name) === '__proto__'
          || keys.has(name(p.name))) return null;
      const v = unwrap(p.initializer);
      if (!ts.isNumericLiteral(v) && !(ts.isPrefixUnaryExpression(v)
          && v.operator === ts.SyntaxKind.MinusToken && ts.isNumericLiteral(v.operand))) return null;
      keys.add(name(p.name));
    }
    // Exclude writes and local escapes/aliases. Exported declarations are still
    // only file-local evidence; this does not certify immutability across files.
    for (const ref of references.get(d) || []) {
      const p = ref.parent;
      if (!(ts.isPropertyAccessExpression(p) || ts.isElementAccessExpression(p))
          || p.expression !== ref || written(p)) return null;
    }
    const result = {declaration: d, keys};
    tables.set(d, result);
    return result;
  }
  function access(n) {
    n = unwrap(n);
    if (!(ts.isElementAccessExpression(n) || ts.isPropertyAccessExpression(n))) return null;
    const receiver = unwrap(n.expression);
    if (!ts.isIdentifier(receiver)) return null;
    const known = table(receiver);
    return known && {table: known, key: ts.isPropertyAccessExpression(n) ? n.name : n.argumentExpression,
      literal: ts.isPropertyAccessExpression(n) || ts.isStringLiteralLike(n.argumentExpression)};
  }
  function sameInput(a, b) {
    a = unwrap(a); b = unwrap(b);
    if (ts.isIdentifier(a) && ts.isIdentifier(b)) return Boolean(binding(a)) && binding(a) === binding(b);
    return ts.isPropertyAccessExpression(a) && ts.isPropertyAccessExpression(b)
      && a.name.text === b.name.text && sameInput(a.expression, b.expression);
  }
  function lookup(n, scope, seen = new Set()) {
    n = unwrap(n);
    const row = access(n);
    if (row && !row.literal && role(unwrap(row.key))) return {...row, input: row.key, aliases:seen};
    if (ts.isBinaryExpression(n) && n.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken && zero(n.right))
      return lookup(n.left, scope, seen);
    if (ts.isConditionalExpression(n) && zero(n.whenFalse)) {
      const found = lookup(n.whenTrue, scope, seen);
      return found && sameInput(n.condition, found.input) ? found : null;
    }
    const d = binding(n);
    if (!isConst(d) || owner(d) !== scope || seen.has(d) || seen.size >= 4
        || (references.get(d) || []).some(written)) return null;
    return lookup(d.initializer, scope, new Set([...seen, d]));
  }
  return node => {
    for (const [value, threshold] of [[node.left, node.right], [node.right, node.left]]) {
      const current = lookup(value, owner(node)), target = access(threshold);
      if (current && target?.literal && current.table === target.table && target.table.keys.has(name(target.key)))
        return {key: 'table:' + target.table.declaration.pos + ':' + name(target.key),
          table: editKeys ? [target.table.declaration, ...current.aliases].map(d => d.getText(source)) : undefined};
    }
    return null;
  };
};
