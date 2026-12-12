// Compare a GET's two direct setter calls with a rendered zero-length
// branch on the same state. Other error UI or deliberate concealment may
// already make this appropriate. Do not infer that a view was reached.
const {readBindings} = require('./jsx_read_links.cjs');

module.exports = function emptyRead(ts, file, checker, root, branches, views) {
  const {declaration, imported, member, callback, owner, stateFor, readsApi} = readBindings(ts, file, checker, root);
  const line = node => file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1;
  function setter(statement) {
    if (ts.isBlock(statement) && statement.statements.length === 1) statement = statement.statements[0];
    if (!ts.isExpressionStatement(statement)) return;
    const call = statement.expression;
    if (ts.isCallExpression(call) && call.arguments.length === 1 && !call.questionDotToken &&
        ts.isIdentifier(call.expression)) return call;
  }
  function payload(node) {
    while (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)) node = node.expression;
    return node;
  }
  function returned(node) {
    for (let parent = node.parent; parent; node = parent, parent = node.parent) {
      if (ts.isReturnStatement(parent)) return true;
      if (ts.isParenthesizedExpression(parent) || ts.isJsxElement(parent) || ts.isJsxFragment(parent) ||
          ts.isJsxExpression(parent) || (ts.isConditionalExpression(parent) && parent.condition !== node) ||
          (ts.isBinaryExpression(parent) && parent.right === node &&
            parent.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken)) continue;
      return false;
    }
    return false;
  }
  function writesEmpty(value, field) {
    if (field) {
      if (!ts.isObjectLiteralExpression(value) || value.properties.some(p =>
          ts.isSpreadAssignment(p) || ts.isComputedPropertyName(p.name))) return false;
      const property = value.properties.findLast(p => p.name.text === field);
      if (!property || !ts.isPropertyAssignment(property)) return false;
      value = payload(property.initializer);
    }
    return ts.isArrayLiteralExpression(value) && !value.elements.length;
  }
  const collections = new Map();
  for (const view of views) {
    const rendered = payload(view.parent.whenTrue);
    if (!(ts.isJsxElement(rendered) || ts.isJsxSelfClosingElement(rendered)) || !returned(view.parent)) continue;
    const collection = view.left.expression;
    const field = ts.isPropertyAccessExpression(collection) ? collection.name.text : null;
    const state = declaration(field ? collection.expression : collection);
    if (!state || owner(view) !== owner(state)) continue;
    if (!collections.has(state)) collections.set(state, new Map());
    collections.get(state).set(field, view);
  }
  if (!collections.size) return;
  for (const branch of branches) {
    const handler = owner(branch), then = handler?.parent;
    if (!callback(handler) || !ts.isCallExpression(then) || then.arguments[0] !== handler ||
        !member(then.expression, 'then') || !readsApi(then.expression.expression)) continue;
    const effect = owner(then), hook = effect?.parent;
    if (!callback(effect) || !ts.isCallExpression(hook) || hook.arguments[0] !== effect ||
        !imported(hook.expression, 'useEffect', 'react')) continue;
    const result = handler.parameters[0];
    if (!result || !ts.isIdentifier(result.name) || result.dotDotDotToken ||
        declaration(branch.expression.expression) !== result) continue;
    const success = setter(branch.thenStatement), failure = setter(branch.elseStatement);
    if (!success || !failure) continue;
    const component = owner(hook), binding = declaration(success.expression);
    const state = component && stateFor(binding, component);
    if (!collections.has(state) || declaration(failure.expression) !== binding) continue;
    const value = payload(success.arguments[0]);
    if (!member(value, 'data') || declaration(value.expression) !== result) continue;
    for (const [field, view] of collections.get(state)) {
      if (!writesEmpty(payload(failure.arguments[0]), field)) continue;
      return {write:line(failure), view:line(view)};
    }
  }
};
