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
  return {promiseValue, matcherIssues};
};
