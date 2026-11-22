// Review a generated JSX file without importing it. Sorting a copy cannot reorder its source array.
const fs = require('node:fs');
const path = require('node:path');
const [root, file] = process.argv.slice(2);
const ts = require(path.join(root, 'node_modules/typescript'));
const sf = ts.createSourceFile(file, fs.readFileSync(path.join(root, file), 'utf8'),
  ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);

function sortedFrom(node) {
  if (ts.isParenthesizedExpression(node)) return sortedFrom(node.expression);
  if (ts.isIdentifier(node)) return {source: node.text, sorted: false};
  if (ts.isConditionalExpression(node)) {
    const yes = sortedFrom(node.whenTrue), no = sortedFrom(node.whenFalse);
    if (yes && no && yes.source === no.source) return {source: yes.source, sorted: yes.sorted || no.sorted};
  }
  if (!ts.isCallExpression(node) || !ts.isPropertyAccessExpression(node.expression)) return;
  const {name, expression: array} = node.expression;
  if (name.text === 'toSorted' && ts.isIdentifier(array)) return {source: array.text, sorted: true};
  if (name.text !== 'sort' || !ts.isArrayLiteralExpression(array) || array.elements.length !== 1) return;
  const item = array.elements[0];
  if (ts.isSpreadElement(item) && ts.isIdentifier(item.expression)) return {source: item.expression.text, sorted: true};
}

function inspect(node) {
  if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer
      && ts.isVariableDeclarationList(node.parent) && (node.parent.flags & ts.NodeFlags.Const)
      && ts.isVariableStatement(node.parent.parent)) {
    const list = sortedFrom(node.initializer);
    const body = node.parent.parent.parent;
    // Require the declaration and the rendered map to belong to the same function body.
    if (list?.sorted && ts.isBlock(body) && ts.isFunctionLike(body.parent)) {
      let used = false, render;
      function scan(child, inFunction) {
        if (ts.isIdentifier(child) && child !== node.name && child.text === node.name.text) used = true;
        if (!inFunction && ts.isCallExpression(child) && ts.isPropertyAccessExpression(child.expression)
            && child.expression.name.text === 'map' && ts.isIdentifier(child.expression.expression)
            && child.expression.expression.text === list.source && ts.isJsxExpression(child.parent)
            && (ts.isJsxElement(child.parent.parent) || ts.isJsxFragment(child.parent.parent))
            && ts.findAncestor(child, ts.isReturnStatement)?.parent === body) render = child;
        ts.forEachChild(child, next => scan(next, inFunction || ts.isFunctionLike(child)));
      }
      scan(body, false);
      if (render && !used) {
        const line = n => sf.getLineAndCharacterOfPosition(n.getStart(sf)).line + 1;
        console.log(file + ':' + line(node) + ' computes ' + node.name.text + ' from ' + list.source
          + ', but the sorted result is unused. JSX at line ' + line(render) + ' renders ' + list.source
          + '.map(). Check the required visible order after activating each sort control.');
      }
    }
  }
  ts.forEachChild(node, inspect);
}
inspect(sf);
