// A native paste handler reads the payload, then a ref branch cancels the
// event and returns without consulting that payload. A guard may be intentional.
module.exports = function clipboardBranch(ts, handler, {symbol, visit, unwrap, checker, refs}) {
  if (!ts.isBlock(handler.body) || handler.parameters.length !== 1) return;
  const param = handler.parameters[0].name;
  if (!ts.isIdentifier(param) || !symbol(param)) return;
  const event = symbol(param);
  const isEvent = node => ts.isIdentifier(node) && symbol(node) === event;
  const member = (node, name) => node && ts.isPropertyAccessExpression(node) && node.name.text === name;
  // Check a useRef itself or a field reached through a local snapshot of one.
  const knownRef = node => ts.isIdentifier(node) && refs.has(symbol(node));
  function fromRef(node) {
    if (knownRef(node)) return true;
    if (!ts.isPropertyAccessExpression(node) || !ts.isIdentifier(node.expression)) return false;
    const binding = symbol(node.expression)?.valueDeclaration;
    if (!binding || !ts.isVariableDeclaration(binding) || !(binding.parent.flags & ts.NodeFlags.Const)) return false;
    const value = unwrap(binding.initializer);
    return member(value, 'current') && knownRef(value.expression);
  }
  const statements = handler.body.statements;
  for (const [index, statement] of statements.entries()) {
    if (!ts.isVariableStatement(statement) || !(statement.declarationList.flags & ts.NodeFlags.Const)) continue;
    const [decl, extra] = statement.declarationList.declarations;
    if (!decl || extra || !ts.isIdentifier(decl.name)) continue;
    let read = unwrap(decl.initializer);
    if (read && ts.isBinaryExpression(read) && read.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken)
      read = unwrap(read.left);
    if (!read || !ts.isCallExpression(read) || !member(read.expression, 'getData')) continue;
    const data = read.expression.expression;
    if (!member(data, 'clipboardData') || !isEvent(data.expression)) continue;
    const guard = statements[index + 1];
    if (!guard || !ts.isIfStatement(guard) || guard.elseStatement || !member(guard.expression, 'current')
      || !fromRef(guard.expression.expression) || !ts.isBlock(guard.thenStatement)) continue;
    const body = guard.thenStatement.statements, last = body.at(-1);
    if (!last || !ts.isReturnStatement(last) || last.expression) continue;
    const cancel = body.find(node => {
      if (!ts.isExpressionStatement(node) || !ts.isCallExpression(node.expression)) return false;
      const fn = node.expression.expression;
      return member(fn, 'preventDefault') && isEvent(fn.expression);
    });
    if (!cancel) continue;
    const payload = symbol(decl.name);
    const refers = node => ts.isShorthandPropertyAssignment(node.parent)
      ? checker.getShorthandAssignmentValueSymbol(node.parent) : symbol(node);
    let consulted = false, later = false;
    visit(guard, node => {
      if (ts.isIdentifier(node) && (refers(node) === payload ||
          (refers(node) === event && node !== cancel.expression.expression.expression))) consulted = true;
    });
    for (const step of statements.slice(index + 2))
      visit(step, node => { if (ts.isIdentifier(node) && refers(node) === payload) later = true; });
    if (payload && !consulted && later) return {guard, value: decl.name.text};
  }
};
