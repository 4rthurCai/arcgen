// Test author diagnostics only. Never rewrite a receiver, locator or expected value.
module.exports = function testValues(ts, checker) {
  const locatorMatchers = new Set(['toBeAttached', 'toBeChecked', 'toBeDisabled', 'toBeEditable',
    'toBeEmpty', 'toBeEnabled', 'toBeFocused', 'toBeHidden', 'toBeInViewport', 'toBeVisible',
    'toContainClass', 'toContainText', 'toHaveAccessibleDescription', 'toHaveAccessibleErrorMessage',
    'toHaveAccessibleName', 'toHaveAttribute', 'toHaveClass', 'toHaveCount', 'toHaveCSS',
    'toHaveId', 'toHaveJSProperty', 'toHaveRole', 'toHaveText', 'toHaveValue', 'toHaveValues']);
  const unwrap = node => {
    while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
      || ts.isNonNullExpression(node) || ts.isSatisfiesExpression(node))) node = node.expression;
    return node;
  };
  function promiseValue(node) {
    const type = checker.getTypeAtLocation(node), symbol = type.getSymbol();
    // Unknown/union values and custom classes called Promise are not proof.
    return !(type.flags & (ts.TypeFlags.Any | ts.TypeFlags.Unknown | ts.TypeFlags.Union))
      && symbol?.getName() === 'Promise'
      && symbol.declarations?.some(declaration => {
        const source = declaration.getSourceFile();
        return source.isDeclarationFile && source.hasNoDefaultLib;
      });
  }
  function fixtureExpect(node) {
    node = unwrap(node);
    if (!node || !ts.isIdentifier(node)) return false;
    const declarations = checker.getSymbolAtLocation(node)?.declarations || [];
    return declarations.some(declaration => ts.isImportSpecifier(declaration)
      && !declaration.isTypeOnly && !declaration.parent.parent.isTypeOnly
      && (declaration.propertyName || declaration.name).text === 'expect'
      && declaration.parent.parent.parent.moduleSpecifier.text === '../harness/acceptance_fixture.cjs');
  }
  function matcherIssues(source) {
    const issues = [];
    function visit(node) {
      if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)
        && locatorMatchers.has(node.expression.name.text)) {
        let target = unwrap(node.expression.expression);
        while (target && ts.isPropertyAccessExpression(target) && target.name.text === 'not')
          target = unwrap(target.expression);
        if (target && ts.isCallExpression(target)) {
          const fn = unwrap(target.expression);
          const recognized = fixtureExpect(fn) || (fn && ts.isPropertyAccessExpression(fn)
            && fn.name.text === 'soft' && fixtureExpect(fn.expression));
          const receiver = target.arguments[0];
          if (recognized && receiver && promiseValue(receiver)) issues.push({
            start: receiver.getStart(source), message: node.expression.name.text
              + ' requires a Locator, but this argument is a Promise. Await the helper result '
              + 'before passing it to expect, or return the Locator synchronously. '
              + 'Awaiting expect(...).matcher(...) does not await its argument. Keep the source action and outcome.'
          });
        }
      }
      ts.forEachChild(node, visit);
    }
    visit(source);
    return issues;
  }
  function fixtureImportCalls(source, diagnostics) {
    const missing = new Map(), issues = [];
    for (const diagnostic of diagnostics) {
      if (![2305, 2724].includes(diagnostic.code) || diagnostic.start === undefined) continue;
      const token = ts.getTokenAtPosition(source, diagnostic.start);
      const binding = ts.findAncestor(token, ts.isImportSpecifier);
      if (!binding || binding.isTypeOnly || binding.parent.parent.isTypeOnly) continue;
      const declaration = binding.parent.parent.parent;
      if (!ts.isImportDeclaration(declaration) || !ts.isStringLiteral(declaration.moduleSpecifier)
        || declaration.moduleSpecifier.text !== '../harness/acceptance_fixture.cjs') continue;
      const symbol = checker.getSymbolAtLocation(binding.name);
      if (symbol) missing.set(symbol, diagnostic);
    }
    // Listing does not execute callbacks. Attribute a direct unavailable call to
    // its actual use, so a valid sibling need not be regenerated. An unused
    // import, optional call or locally shadowed name is outside this check.
    // Like the other typed-call diagnostics this validates syntax/bindings,
    // not reachability: a dormant call still names an unavailable operation.
    function visit(node) {
      if (ts.isCallExpression(node) && !node.questionDotToken) {
        const callee = unwrap(node.expression);
        const diagnostic = callee && ts.isIdentifier(callee)
          && missing.get(checker.getSymbolAtLocation(callee));
        if (diagnostic) issues.push({start: callee.getStart(source), code: diagnostic.code,
          message: ts.flattenDiagnosticMessageText(diagnostic.messageText, ' ')});
      }
      ts.forEachChild(node, visit);
    }
    if (missing.size) visit(source);
    return issues;
  }
  return {promiseValue, matcherIssues, fixtureImportCalls};
};
