// Advisory for a GET list whose query-derived local is only echoed in JSON.
// Describe the direct data flow. A helper or the client may intentionally do the filtering.
module.exports = function reviewQuery(ts, handler, lists) {
  if (!ts.isBlock(handler.body) || handler.parameters.length < 2 || !lists.size) return [];
  const [req, res] = handler.parameters.map(p => p.name);
  if (!ts.isIdentifier(req) || !ts.isIdentifier(res)) return [];
  const id = (node, name) => ts.isIdentifier(node) && node.text === name;
  const prop = (node, name) => ts.isPropertyAccessExpression(node) && node.name.text === name;
  const reads = new Map();
  const parameters = new Map();
  let dynamic = false;
  function collect(node) {
    if (ts.isIdentifier(node)) {
      const p = node.parent;
      if (!(ts.isPropertyAccessExpression(p) && p.name === node) &&
          !(ts.isPropertyAssignment(p) && p.name === node)) {
        if (!reads.has(node.text)) reads.set(node.text, []);
        reads.get(node.text).push(node);
      }
    }
    if (ts.isElementAccessExpression(node) && id(node.expression, req.text)) dynamic = true;
    if (prop(node, 'query') && id(node.expression, req.text)) {
      const parent = node.parent;
      if (!ts.isPropertyAccessExpression(parent) || parent.expression !== node) dynamic = true;
      else parameters.set(parent.name.text, (parameters.get(parent.name.text) || 0) + 1);
    }
    ts.forEachChild(node, collect);
  }
  collect(handler.body);
  if (dynamic) return [];

  function parameter(node) {
    if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)) return parameter(node.expression);
    if (ts.isBinaryExpression(node) && [ts.SyntaxKind.QuestionQuestionToken,
        ts.SyntaxKind.BarBarToken].includes(node.operatorToken.kind)) return parameter(node.left);
    if (ts.isCallExpression(node) && id(node.expression, 'String') && node.arguments.length === 1)
      return parameter(node.arguments[0]);
    if (ts.isPropertyAccessExpression(node) && prop(node.expression, 'query') &&
        id(node.expression.expression, req.text)) return node.name.text;
  }
  function listField(field) {
    if (ts.isShorthandPropertyAssignment(field)) return lists.has(field.name.text);
    if (!ts.isPropertyAssignment(field)) return false;
    const value = field.initializer;
    const receiver = ts.isCallExpression(value) && prop(value.expression, 'map')
      ? value.expression.expression : value;
    return ts.isIdentifier(receiver) && lists.has(receiver.text);
  }

  const candidates = new Map();
  for (const stmt of handler.body.statements) {
    if (ts.isVariableStatement(stmt) && (stmt.declarationList.flags & ts.NodeFlags.Const)) {
      for (const decl of stmt.declarationList.declarations) {
        if (!decl.initializer || !ts.isIdentifier(decl.name)) continue;
        const key = parameter(decl.initializer);
        const refs = reads.get(decl.name.text);
        if (key && parameters.get(key) === 1 && refs?.length === 2 && refs[0] === decl.name)
          candidates.set(refs[1], {key, name:decl.name.text, declaration:decl});
      }
    }
    if (!ts.isReturnStatement(stmt) && !ts.isExpressionStatement(stmt)) continue;
    const call = stmt.expression;
    if (!call || !ts.isCallExpression(call) || !prop(call.expression, 'json') ||
        !id(call.expression.expression, res.text) || call.arguments.length !== 1 ||
        !ts.isObjectLiteralExpression(call.arguments[0])) continue;
    const fields = call.arguments[0].properties;
    if (!fields.some(listField)) continue;
    for (const field of fields) {
      const use = ts.isShorthandPropertyAssignment(field) ? field.name :
        ts.isPropertyAssignment(field) ? field.initializer : undefined;
      if (candidates.has(use)) return [candidates.get(use)];
    }
  }
  return [];
};
