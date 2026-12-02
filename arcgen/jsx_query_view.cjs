// An effect runs after rendering. A form selected by its copied query value
// can still accept input intended for the newly navigated form.
module.exports = function queryView(ts, file, checker) {
  const declaration = node => node && ts.isIdentifier(node)
    ? checker.getSymbolAtLocation(node)?.declarations?.[0]
    : undefined;
  function imported(call, name, module) {
    if (!call || !ts.isCallExpression(call)) return false;
    const binding = declaration(call.expression);
    return binding && ts.isImportSpecifier(binding) && (binding.propertyName ?? binding.name).text === name
      && module.test(binding.parent.parent.parent.moduleSpecifier.text);
  }
  function unwrap(node) {
    while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
        || ts.isSatisfiesExpression(node) || ts.isNonNullExpression(node))) node = node.expression;
    return node;
  }
  function queryValue(node, seen = new Set()) {
    const binding = declaration(node);
    if (!binding || seen.has(binding) || !ts.isVariableDeclaration(binding)
        || !(binding.parent.flags & ts.NodeFlags.Const)) return false;
    seen.add(binding);
    let read = unwrap(binding.initializer);
    // A literal default does not turn a URL-selected view into an editable draft.
    if (read && ts.isBinaryExpression(read)
        && [ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken].includes(read.operatorToken.kind)
        && ts.isStringLiteralLike(unwrap(read.right))) read = unwrap(read.left);
    if (read && ts.isIdentifier(read)) return queryValue(read, seen);
    if (!read || !ts.isCallExpression(read) || !ts.isPropertyAccessExpression(read.expression)
        || read.expression.name.text !== 'get' || read.arguments.length !== 1
        || !ts.isStringLiteralLike(read.arguments[0])) return false;
    return imported(declaration(read.expression.expression)?.initializer, 'useSearchParams', /\/lib\/router$/);
  }
  const views = new Set(), copies = [];
  function visit(node) {
    if (ts.isJsxExpression(node) && !ts.isJsxAttribute(node.parent)) {
      const expression = node.expression;
      const condition = expression && (ts.isConditionalExpression(expression) ? expression.condition
        : ts.isBinaryExpression(expression) && expression.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken
          ? expression.left : null);
      if (condition && ts.isBinaryExpression(condition) && condition.operatorToken.kind === ts.SyntaxKind.EqualsEqualsEqualsToken
          && ts.isStringLiteralLike(condition.right) && ts.forEachChild(expression, containsJsx)) {
        views.add(declaration(condition.left));
      }
    }
    if (ts.isCallExpression(node) && node.arguments.length === 1 && queryValue(node.arguments[0])) {
      const setter = declaration(node.expression);
      const callback = ts.findAncestor(node, ts.isFunctionLike);
      if (setter && ts.isBindingElement(setter) && ts.isArrayBindingPattern(setter.parent)
          && setter === setter.parent.elements[1] && imported(setter.parent.parent.initializer, 'useState', /^react$/)
          && imported(callback?.parent, 'useEffect', /^react$/) && callback.parent.arguments[0] === callback) {
        const deps = callback.parent.arguments[1];
        if (deps && ts.isArrayLiteralExpression(deps)
            && deps.elements.some(dep => declaration(dep) === declaration(node.arguments[0]))) {
          copies.push({field:setter.parent.elements[0], node});
        }
      }
    }
    ts.forEachChild(node, visit);
  }
  function containsJsx(node) {
    return ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node) || ts.isJsxFragment(node)
      || ts.forEachChild(node, containsJsx);
  }
  visit(file);
  const copy = copies.find(copy => views.has(copy.field));
  return copy && {line:file.getLineAndCharacterOfPosition(copy.node.getStart(file)).line + 1,
    field:copy.field.name.getText(file)};
};
