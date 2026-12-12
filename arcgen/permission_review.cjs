// A source-triggered advisory, not a permission oracle or an automatic rewrite.
module.exports = (ts, source, constraints, editKeys = false) => {
  if (!constraints.length || source.parseDiagnostics.length) return [];
  const findings = [];
  let tableComparison;
  const unwrap = n => {
    while (ts.isParenthesizedExpression(n) || ts.isAsExpression(n) || ts.isNonNullExpression(n)) n = n.expression;
    return n;
  };
  const roleInput = n => {
    n = unwrap(n);
    return (ts.isIdentifier(n) && /role$/i.test(n.text)) ||
      (ts.isPropertyAccessExpression(n) && /role$/i.test(n.name.text));
  };
  function rejects(branch, responseName) {
    let found = false;
    const deniedStatus = n => n && ts.isNumericLiteral(n) && ['401', '403'].includes(n.text);
    const isResponse = n => n && ts.isIdentifier(n) && n.text === responseName;
    function denial(value) {
      value = unwrap(value);
      // A direct responder helper, or a response.status(...).json/end chain.
      if (ts.isCallExpression(value) && ts.isIdentifier(value.expression) &&
          isResponse(value.arguments[0]) && deniedStatus(value.arguments[1])) return true;
      while (ts.isCallExpression(value) && ts.isPropertyAccessExpression(value.expression)) {
        const member = value.expression;
        if (member.name.text === 'status' && isResponse(member.expression) && deniedStatus(value.arguments[0])) return true;
        value = unwrap(member.expression);
      }
      return false;
    }
    function visit(node) {
      if (ts.isFunctionLike(node)) return;
      if (ts.isReturnStatement(node) && node.expression && denial(node.expression)) found = true;
      ts.forEachChild(node, visit);
    }
    visit(branch);
    return found;
  }
  function mutationHandler(node) {
    for (let p = node.parent; p; p = p.parent) {
      if (!ts.isFunctionLike(p)) continue;
      const call = p.parent;
      return ts.isCallExpression(call) && ts.isPropertyAccessExpression(call.expression) &&
        ['post', 'put', 'patch', 'delete'].includes(call.expression.name.text) &&
        call.arguments.at(-1) === p && ts.isStringLiteralLike(call.arguments[0]) &&
        call.arguments[0].text.startsWith('/') ? p : null;
    }
    return null;
  }
  function permissionUse(node, returned = false) {
    for (let child = node, p = node.parent; p; child = p, p = p.parent) {
      if (ts.isPropertyAssignment(p)) {
        if (p.initializer !== child) return false;
        if (/^can[A-Z]/.test(p.name.text || '')) return 'permission';
        if (returned && ts.isObjectLiteralExpression(p.parent)) {
          let object = p.parent;
          while (ts.isParenthesizedExpression(object.parent) || ts.isAsExpression(object.parent)
              || ts.isNonNullExpression(object.parent)) object = object.parent;
          if (ts.isReturnStatement(object.parent) || ts.isArrowFunction(object.parent)
              && object.parent.body === object) return 'returned';
        }
        return false;
      }
      if (ts.isIfStatement(p)) {
        const handler = mutationHandler(p), response = handler?.parameters[1]?.name;
        return p.expression === child && response && ts.isIdentifier(response) && rejects(p.thenStatement, response.text);
      }
      if (ts.isParenthesizedExpression(p) || ts.isAsExpression(p) || ts.isNonNullExpression(p)) continue;
      if (ts.isPrefixUnaryExpression(p) && p.operator === ts.SyntaxKind.ExclamationToken) continue;
      if (ts.isBinaryExpression(p) && [ts.SyntaxKind.AmpersandAmpersandToken,
          ts.SyntaxKind.BarBarToken].includes(p.operatorToken.kind)) continue;
      return false;
    }
    return false;
  }
  // Anchor repeated edit advice to the actual policy sites. Unrelated lines
  // inserted before a guard move its citation but leave its evidence intact.
  function site(node) {
    if (!editKeys) return;
    const where = [];
    let property = false;
    for (let p = node.parent; p && p !== source; p = p.parent) {
      if (ts.isPropertyAssignment(p)) {
        where.push(property ? p.name.getText(source) : p.getText(source));
        property = true;
      }
      if (ts.isFunctionDeclaration(p) || ts.isMethodDeclaration(p) || ts.isVariableDeclaration(p))
        where.push(p.name?.getText(source));
      if (ts.isIfStatement(p)) where.push(p.expression.getText(source));
      if (ts.isCallExpression(p) && p.arguments.length && ts.isStringLiteralLike(p.arguments[0]))
        where.push(p.expression.getText(source), p.arguments[0].text);
    }
    return where;
  }
  function visit(node) {
    if (ts.isBinaryExpression(node) && [ts.SyntaxKind.LessThanToken, ts.SyntaxKind.LessThanEqualsToken,
        ts.SyntaxKind.GreaterThanToken, ts.SyntaxKind.GreaterThanEqualsToken].includes(node.operatorToken.kind)) {
      const left = unwrap(node.left), right = unwrap(node.right);
      if (ts.isCallExpression(left) && ts.isCallExpression(right) &&
          ts.isIdentifier(left.expression) && ts.isIdentifier(right.expression) &&
          left.expression.text === right.expression.text && left.arguments.length === 1 && right.arguments.length === 1 &&
          ((roleInput(left.arguments[0]) && ts.isStringLiteralLike(right.arguments[0])) ||
           (roleInput(right.arguments[0]) && ts.isStringLiteralLike(left.arguments[0]))) && permissionUse(node)) {
        const line = source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
        const threshold = ts.isStringLiteralLike(left.arguments[0]) ? left.arguments[0] : right.arguments[0];
        findings.push({line, site: site(node), expression: node.getText(source), key: left.expression.text + ':' + threshold.text});
      } else if (permissionUse(node, true)) {
        tableComparison ||= require('./role_table.cjs')(ts, source, editKeys);
        const match = tableComparison(node);
        if (match) findings.push({...match, line: source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1,
          site: site(node), expression: node.getText(source), returned: permissionUse(node, true) === 'returned'});
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  if (!findings.length) return [];
  const rule = constraints[0];
  // Repeated uses of one threshold must not hide a different operation's threshold.
  const byThreshold = new Map();
  for (const finding of findings) {
    const previous = byThreshold.get(finding.key);
    if (!previous || previous.returned && !finding.returned) byThreshold.set(finding.key, finding);
  }
  const distinct = [...byThreshold.values()];
  const description = distinct.every(f => f.returned)
    ? 'This file includes returned role-threshold flags whose use sites are unverified: '
    : distinct.some(f => f.returned)
      ? 'This file includes permission decisions and returned role-threshold flags (returned-flag use sites are unverified): '
      : 'This file uses ordered role comparisons for permission decisions: ';
  // The table key uses a source position for within-file grouping. Preserve its
  // equivalence classes and declaration bytes across edits, without the offset.
  let identity;
  if (editKeys) {
    const groups = new Map(distinct.map((f, index) => [f.key, index]));
    identity = [rule, findings.map(f => [groups.get(f.key), f.table, f.expression, f.returned, f.site])];
  }
  return [{line: distinct[0].line, identity, message: `Source ${rule.requirement} says "${rule.text}". ` +
    description +
    distinct.slice(0, 3).map(f => `line ${f.line}: ${f.expression}` + (f.returned ? ' (returned flag)' : '')).join('; ') +
    (distinct.length > 3 ? `; ${distinct.length - 3} other role thresholds omitted` : '') +
    '. Check whether this source rule governs the operation, then verify its explicit allowed and denied roles before changing it; ' +
    'a role ordering alone does not establish eligibility. This is a review lead, not proof of a defect.'}];
};
