// Find one message expression rendered by both a page and its dialog in the same return.
module.exports = function feedbackCopies(ts, elements, role, tagName, sf, isModalDialog) {
  const groups = new Map();
  for (const node of elements) {
    const parts = node.children.filter(child => !ts.isJsxText(child) || child.text.trim());
    if (parts.length !== 1 || !ts.isJsxExpression(parts[0]) || !parts[0].expression
        || !ts.isIdentifier(parts[0].expression)) continue;
    const field = parts[0].expression.text;
    let dialog = false, unconditional = true, wrapper, parent = node.parent;
    for (; parent && !ts.isReturnStatement(parent) && !ts.isFunctionLike(parent); parent = parent.parent) {
      if (ts.isJsxElement(parent)) {
        if (role(parent) === 'dialog' || role(parent) === 'alertdialog') dialog = true;
        if (!wrapper && !/^[a-z]/.test(tagName(parent)) && !isModalDialog(parent)) wrapper = parent;
      } else if (ts.isBinaryExpression(parent) && parent.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken
          && ts.isIdentifier(parent.left) && parent.left.text === field) {
        continue;
      } else if (!ts.isJsxFragment(parent) && !ts.isJsxExpression(parent) && !ts.isParenthesizedExpression(parent)) {
        unconditional = false;
      }
    }
    if (!parent || !(ts.isReturnStatement(parent) || ts.isArrowFunction(parent)) || (!dialog && !unconditional)) continue;
    const key = [parent.pos, wrapper?.pos, field].join(':');
    if (!groups.has(key)) groups.set(key, {field, page: [], dialog: []});
    groups.get(key)[dialog ? 'dialog' : 'page'].push(sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1);
  }
  return [...groups.values()].filter(group => group.page.length && group.dialog.length);
};
