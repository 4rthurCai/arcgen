// Shared by source collection and Vite. Edit real JSX nodes, never printed code examples.
module.exports = function normalizeForms(ts, code, file = 'file.tsx') {
  const source = ts.createSourceFile(file, code, ts.ScriptTarget.Latest, false, ts.ScriptKind.TSX);
  if (source.parseDiagnostics?.length) return code;
  const changes = [];
  const named = (node, name) => ts.isJsxAttribute(node)
    && ts.isIdentifier(node.name) && node.name.text === name;
  const textTypes = new Set(['password', 'text', 'email', 'tel', 'url']);

  function possibleTypes(value) {
    if (!value) return null;
    if (ts.isStringLiteralLike(value)) return [value.text.toLowerCase()];
    if (ts.isJsxExpression(value) || ts.isParenthesizedExpression(value)
        || ts.isAsExpression(value) || ts.isTypeAssertionExpression(value)
        || ts.isNonNullExpression(value) || ts.isSatisfiesExpression(value))
      return possibleTypes(value.expression);
    if (ts.isConditionalExpression(value)) {
      const yes = possibleTypes(value.whenTrue), no = possibleTypes(value.whenFalse);
      return yes && no ? [...yes, ...no] : null;
    }
    return null;
  }

  function visit(node) {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && ts.isIdentifier(node.tagName)) {
      const attributes = node.attributes.properties;
      if (node.tagName.text === 'form' && !attributes.some(attribute => named(attribute, 'noValidate')))
        changes.push([node.tagName.end, ' noValidate']);
      if (node.tagName.text === 'input' && !attributes.some(attribute => named(attribute, 'role'))) {
        let type = null;
        for (const attribute of attributes) {
          if (ts.isJsxSpreadAttribute(attribute)) type = null;
          else if (named(attribute, 'type')) type = possibleTypes(attribute.initializer);
        }
        // Text-like alternatives can become comboboxes through list, including spread props.
        const mayHaveList = attributes.some(attribute => ts.isJsxSpreadAttribute(attribute) || named(attribute, 'list'));
        if (type?.includes('password') && type.every(value => textTypes.has(value))
            && (!mayHaveList || type.every(value => value === 'password')))
          changes.push([node.tagName.end, ' role="textbox"']);
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  for (const [position, text] of changes.sort((a, b) => b[0] - a[0]))
    code = code.slice(0, position) + text + code.slice(position);
  return code;
};
