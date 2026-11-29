// Only inspect a collection whose content is a single mapping, possibly with
// a layout wrapper and an empty state. A map elsewhere could render badges
// inside a record that already has its own role and name.
module.exports = function bareRecordLine(ts, scope, file) {
  const singleChild = node => {
    const children = node.children.filter(child => !ts.isJsxText(child) || child.text.trim());
    return children.length === 1 ? children[0] : undefined;
  };
  const plain = (node, tags, attrs) => ts.isJsxElement(node)
    && tags.includes(node.openingElement.tagName.getText(file))
    && node.openingElement.attributes.properties.every(attr =>
      ts.isJsxAttribute(attr) && attrs.includes(attr.name.text));
  function inspect(node) {
    if (!node) return;
    if (ts.isParenthesizedExpression(node) || ts.isJsxExpression(node)) return inspect(node.expression);
    if (ts.isJsxFragment(node)) return inspect(singleChild(node));
    if (plain(node, ['div', 'span'], ['className'])) return inspect(singleChild(node));
    if (ts.isConditionalExpression(node)) return inspect(node.whenTrue) || inspect(node.whenFalse);
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken)
      return inspect(node.right);
    if (!ts.isCallExpression(node) || !ts.isPropertyAccessExpression(node.expression)
        || node.expression.name.text !== 'map') return;
    const callback = node.arguments[0];
    if (!callback || !ts.isArrowFunction(callback) || !callback.parameters.length) return;
    let item = callback.body;
    if (ts.isBlock(item) && item.statements.length === 1 && ts.isReturnStatement(item.statements[0]))
      item = item.statements[0].expression;
    if (!item) return;
    while (ts.isParenthesizedExpression(item)) item = item.expression;
    if (!plain(item, ['span', 'div'], ['key', 'className'])) return;
    const child = singleChild(item);
    if (!child || !ts.isJsxExpression(child) || !child.expression) return;
    let value = child.expression;
    while (ts.isPropertyAccessExpression(value)) value = value.expression;
    if (ts.isIdentifier(value) && value.text === callback.parameters[0].name.getText(file))
      return file.getLineAndCharacterOfPosition(item.getStart(file)).line + 1;
  }
  if (ts.isJsxElement(scope)) return inspect(singleChild(scope));
};
