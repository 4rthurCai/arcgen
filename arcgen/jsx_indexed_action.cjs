// An index check is evidence about this render site only. Other actions may exist.
module.exports = function firstPosition(ts, node, checker, links, role) {
  const kind = ts.SyntaxKind;
  const tag = node.openingElement || node;
  const name = tag.tagName.getText();
  if (role === 'button' ? name !== 'button' : name !== 'a' && !links.has(name)) return false;
  const props = tag.attributes.properties;
  if (props.some(attr => ts.isJsxSpreadAttribute(attr)
      || ['aria-hidden', 'hidden', 'role', 'aria-labelledby'].includes(attr.name.text))) return false;
  // The broader inventory also resolves examples and variables by spelling.
  // A position warning needs its own literal name at this render site.
  const label = props.find(attr => attr.name.text === 'aria-label');
  if (label ? !label.initializer || !ts.isStringLiteral(label.initializer)
            : !node.children?.every(ts.isJsxText)) return false;
  function unwrap(n) {
    while (ts.isParenthesizedExpression(n)) n = n.expression;
    return n;
  }
  function gated(n, index) {
    n = unwrap(n);
    if (!ts.isBinaryExpression(n)) return false;
    if (n.operatorToken.kind === kind.AmpersandAmpersandToken)
      return gated(n.left, index) || gated(n.right, index);
    if (n.operatorToken.kind !== kind.EqualsEqualsEqualsToken) return false;
    const a = unwrap(n.left), b = unwrap(n.right);
    const ref = ts.isIdentifier(a) ? a : b;
    const value = ref === a ? b : a;
    return ts.isNumericLiteral(value) && value.text === '0' && ts.isIdentifier(ref)
      && ref.text === index.name.text && checker().getSymbolAtLocation(ref)?.valueDeclaration === index;
  }
  while (ts.isParenthesizedExpression(node.parent)) node = node.parent;
  const gate = node.parent;
  let condition;
  if (ts.isBinaryExpression(gate) && gate.operatorToken.kind === kind.AmpersandAmpersandToken
      && gate.right === node) condition = gate.left;
  if (ts.isConditionalExpression(gate) && gate.whenTrue === node
      && [kind.NullKeyword, kind.FalseKeyword].includes(unwrap(gate.whenFalse).kind)) condition = gate.condition;
  if (!condition) return false;
  let callback = gate.parent;
  while (callback && !ts.isFunctionLike(callback)) callback = callback.parent;
  if (!callback || !ts.isArrowFunction(callback)) return false;
  if (ts.isBlock(callback.body) && (callback.body.statements.length !== 1
      || !ts.isReturnStatement(callback.body.statements[0]))) return false;
  const link = links.get(name);
  if (link && (link.isTypeOnly || link.parent.parent.isTypeOnly
      || !checker().getSymbolAtLocation(tag.tagName)?.declarations?.includes(link))) return false;
  const call = callback.parent, index = callback.parameters[1];
  return !!index && ts.isIdentifier(index.name) && !index.dotDotDotToken && !index.initializer
    && ts.isCallExpression(call) && call.arguments[0] === callback
    && ts.isPropertyAccessExpression(call.expression) && call.expression.name.text === 'map'
    && gated(condition, index);
};
