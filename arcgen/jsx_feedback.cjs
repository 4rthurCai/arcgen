// Find one message expression rendered by both a page and its dialog in the same return.
module.exports = function feedbackCopies(ts, elements, role, tagName, sf, isModalDialog, checker) {
  const groups = new Map();
  for (const node of elements) {
    const parts = node.children.filter(child => !ts.isJsxText(child) || child.text.trim());
    if (parts.length !== 1 || !ts.isJsxExpression(parts[0]) || !parts[0].expression
        || !ts.isIdentifier(parts[0].expression)) continue;
    const expression = parts[0].expression, field = expression.text;
    const symbol = checker().getSymbolAtLocation(expression);
    if (!symbol?.declarations?.length) continue;
    const plain = role(node) !== 'alert';
    let dialog = false, unconditional = true, guarded = false, wrapper, parent = node.parent;
    for (; parent && !ts.isReturnStatement(parent) && !ts.isFunctionLike(parent); parent = parent.parent) {
      if (ts.isJsxElement(parent)) {
        if (role(parent) === 'dialog' || role(parent) === 'alertdialog') dialog = true;
        if (!wrapper && !/^[a-z]/.test(tagName(parent)) && !isModalDialog(parent)) wrapper = parent;
      } else if (ts.isBinaryExpression(parent) && parent.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken
          && ts.isIdentifier(parent.left) && checker().getSymbolAtLocation(parent.left) === symbol) {
        guarded = true;
        continue;
      } else if (!ts.isJsxFragment(parent) && !ts.isJsxExpression(parent) && !ts.isParenthesizedExpression(parent)) {
        unconditional = false;
      }
    }
    // Plain record values and titles may legitimately appear in both surfaces.
    // Only review a direct text copy gated by the value itself; do not infer an alert role.
    if (plain && !guarded) continue;
    if (!parent || !(ts.isReturnStatement(parent) || ts.isArrowFunction(parent)) || (!dialog && !unconditional)) continue;
    const key = [parent.pos, wrapper?.pos, symbol.declarations[0].pos].join(':');
    if (!groups.has(key)) groups.set(key, {field, page: [], dialog: [], plain: false});
    groups.get(key).plain ||= plain;
    groups.get(key)[dialog ? 'dialog' : 'page'].push(sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1);
  }
  return [...groups.values()].filter(group => group.page.length && group.dialog.length);
};
