// React clears currentTarget when its event handler returns. State updaters may run later.
// Inspect symbol bindings, not setter/event spelling; never execute or rewrite app code.
module.exports = function eventLifetime(ts, source, checker) {
  const hooks = new Set(), namespaces = new Set(), setters = new Set(), events = new Set();
  const nativeControls = new Set(['input', 'select', 'textarea', 'button', 'form']);
  const symbol = node => checker.getSymbolAtLocation(node);
  const unwrap = node => {
    while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
      || ts.isNonNullExpression(node) || ts.isSatisfiesExpression(node))) node = node.expression;
    return node;
  };
  const visit = (node, action) => { action(node); ts.forEachChild(node, child => visit(child, action)); };
  // Only local, explicit guards of this same event binding. Do not infer arbitrary helper behavior.
  function guarded(read, updater) {
    const event = symbol(read.expression);
    const current = node => {
      node = unwrap(node);
      return node && ts.isPropertyAccessExpression(node) && node.name.text === 'currentTarget'
        && ts.isIdentifier(node.expression) && symbol(node.expression) === event;
    };
    function sign(node) {
      node = unwrap(node);
      if (current(node)) return 1;
      if (node && ts.isPrefixUnaryExpression(node) && node.operator === ts.SyntaxKind.ExclamationToken)
        return -sign(node.operand);
      if (node && ts.isBinaryExpression(node)) {
        const pair = current(node.left) ? node.right : current(node.right) ? node.left : undefined;
        if (pair && unwrap(pair).kind === ts.SyntaxKind.NullKeyword) {
          if ([ts.SyntaxKind.ExclamationEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken].includes(node.operatorToken.kind)) return 1;
          if ([ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.EqualsEqualsEqualsToken].includes(node.operatorToken.kind)) return -1;
        }
      }
      return 0;
    }
    const exits = node => node && (ts.isReturnStatement(node) || ts.isThrowStatement(node)
      || ts.isBlock(node) && node.statements.length === 1 && exits(node.statements[0]));
    let child = read;
    for (let parent = read.parent; parent && parent !== updater; child = parent, parent = parent.parent) {
      if (ts.isFunctionLike(parent)) break;
      if (ts.isConditionalExpression(parent)
        && (child === parent.whenTrue && sign(parent.condition) === 1
          || child === parent.whenFalse && sign(parent.condition) === -1)) return true;
      if (ts.isIfStatement(parent)
        && (child === parent.thenStatement && sign(parent.expression) === 1
          || child === parent.elseStatement && sign(parent.expression) === -1)) return true;
      if (ts.isBinaryExpression(parent) && child === parent.right
        && parent.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken && sign(parent.left) === 1) return true;
      if (ts.isBlock(parent)) for (const statement of parent.statements) {
        if (statement === child) break;
        if (ts.isIfStatement(statement) && sign(statement.expression) === -1 && exits(statement.thenStatement)) return true;
      }
    }
    return false;
  }
  for (const node of source.statements) {
    if (!ts.isImportDeclaration(node) || node.moduleSpecifier.text !== 'react') continue;
    const clause = node.importClause;
    if (!clause || clause.isTypeOnly) continue;
    if (clause.name) namespaces.add(symbol(clause.name));
    const bindings = clause.namedBindings;
    if (bindings && ts.isNamespaceImport(bindings)) namespaces.add(symbol(bindings.name));
    if (bindings && ts.isNamedImports(bindings)) for (const item of bindings.elements) {
      if (!item.isTypeOnly && (item.propertyName || item.name).text === 'useState') hooks.add(symbol(item.name));
    }
  }
  const stateHook = node => ts.isIdentifier(node) ? hooks.has(symbol(node))
    : ts.isPropertyAccessExpression(node) && node.name.text === 'useState'
      && namespaces.has(symbol(node.expression));
  visit(source, node => {
    if (ts.isVariableDeclaration(node) && ts.isArrayBindingPattern(node.name)) {
      const call = unwrap(node.initializer), setter = node.name.elements[1];
      if (call && ts.isCallExpression(call) && stateHook(unwrap(call.expression))
        && setter && ts.isBindingElement(setter) && ts.isIdentifier(setter.name)) setters.add(symbol(setter.name));
    }
    if (!ts.isJsxAttribute(node) || !/^on[A-Z]/.test(node.name.text || '')
      || !node.initializer || !ts.isJsxExpression(node.initializer)) return;
    // Custom components/elements may pass ordinary values. Keep this check to native form controls.
    const tag = node.parent.parent.tagName;
    if (!ts.isIdentifier(tag) || !nativeControls.has(tag.text)) return;
    let handler = unwrap(node.initializer.expression);
    if (handler && ts.isIdentifier(handler)) {
      const declaration = symbol(handler)?.valueDeclaration;
      handler = declaration && ts.isVariableDeclaration(declaration)
        ? unwrap(declaration.initializer) : declaration;
    }
    if (handler && (ts.isArrowFunction(handler) || ts.isFunctionExpression(handler)
      || ts.isFunctionDeclaration(handler))) {
      const parameter = handler.parameters[0]?.name;
      if (parameter && ts.isIdentifier(parameter)) events.add(symbol(parameter));
    }
  });
  const findings = new Map();
  visit(source, node => {
    if (!ts.isCallExpression(node) || !setters.has(symbol(unwrap(node.expression)))) return;
    const updater = unwrap(node.arguments[0]);
    if (!updater || !(ts.isArrowFunction(updater) || ts.isFunctionExpression(updater))) return;
    visit(updater.body, read => {
      if (!ts.isPropertyAccessExpression(read) || read.name.text !== 'currentTarget'
        || !ts.isIdentifier(read.expression) || !events.has(symbol(read.expression))) return;
      let base = read;
      while (base.parent && unwrap(base.parent) === read) base = base.parent;
      const dereference = base.parent;
      if (!(ts.isPropertyAccessExpression(dereference) || ts.isElementAccessExpression(dereference))
        || dereference.expression !== base || dereference.questionDotToken || guarded(read, updater)) return;
      const {line} = source.getLineAndCharacterOfPosition(read.getStart(source));
      findings.set(read.pos, {line: line + 1, message: 'A React state updater dereferences event.currentTarget, '
        + 'which is cleared after the event handler returns. Capture the needed value synchronously '
        + 'in the handler, then use that value inside the updater.'});
    });
  });
  return [...findings.values()];
};
