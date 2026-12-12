// Check only direct data flow. A selectable initial value may be a valid
// business choice, or an intentional placeholder. Only a real journey can tell.
const {readBindings} = require('./jsx_read_links.cjs');

// Exclude literal placeholders and unavailable choices. A dynamic list may
// still offer the value, so ask for verification without asserting a reset.
function disabled(ts, attr) {
  return attr.name.text === 'disabled' && (!attr.initializer || ts.isStringLiteral(attr.initializer) ||
    attr.initializer.expression?.kind === ts.SyntaxKind.TrueKeyword);
}

function possibleOption(ts, element, native, options, seed) {
  if (native) return element.children?.some(item => {
    if (ts.isJsxText(item)) return false;
    const tag = item.openingElement || item;
    if (!tag.tagName || tag.tagName.text !== 'option') return true;
    const attrs = tag.attributes.properties;
    if (attrs.some(ts.isJsxSpreadAttribute)) return true;
    const value = attrs.find(p => p.name.text === 'value')?.initializer;
    return !attrs.some(p => disabled(ts, p)) && (!value || !ts.isStringLiteral(value) || value.text === seed);
  });
  if (!options || !ts.isArrayLiteralExpression(options)) return true;
  return options.elements.some(item => {
    if (ts.isStringLiteralLike(item)) return item.text === seed;
    if (!ts.isObjectLiteralExpression(item) || item.properties.some(p => !ts.isPropertyAssignment(p) ||
        ts.isComputedPropertyName(p.name))) return true;
    const value = item.properties.findLast(p => p.name.text === 'value')?.initializer;
    const flag = item.properties.findLast(p => p.name.text === 'disabled')?.initializer;
    return flag?.kind !== ts.SyntaxKind.TrueKeyword && (!value || !ts.isStringLiteralLike(value) || value.text === seed);
  });
}

module.exports = function choiceReset(ts, file, checker, root, elements, widgetRole, updates) {
  const {declaration, imported, member, callback, owner, stateFor, readsApi} = readBindings(ts, file, checker, root);
  const line = node => file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1;
  function unwrap(node) {
    while (ts.isParenthesizedExpression(node)) node = node.expression;
    return node;
  }
  function parameter(fn) {
    const first = fn.parameters[0];
    if (first && !first.dotDotDotToken && ts.isIdentifier(first.name)) return first;
  }
  function chooses(change, native, setter) {
    if (!native && declaration(change) === setter) return true;
    if (!callback(change)) return false;
    const input = parameter(change);
    if (!input) return false;
    const body = change.body;
    const actions = ts.isBlock(body) ? body.statements.filter(ts.isExpressionStatement).map(s => s.expression) : [body];
    return actions.some(action => {
      if (!ts.isCallExpression(action) || declaration(action.expression) !== setter || action.arguments.length !== 1)
        return false;
      const value = action.arguments[0];
      if (!native) return declaration(value) === input;
      return member(value, 'value') && (member(value.expression, 'target') || member(value.expression, 'currentTarget'))
        && declaration(value.expression.expression) === input;
    });
  }
  const fields = new Map();
  for (const element of elements) {
    const tag = element.openingElement || element;
    const native = ts.isIdentifier(tag.tagName) && tag.tagName.text === 'select';
    if (!native && widgetRole(element) !== 'combobox') continue;
    const attrs = tag.attributes.properties;
    if (attrs.some(p => ts.isJsxSpreadAttribute(p) || p.name.text === 'multiple' || disabled(ts, p))) continue;
    function prop(name) {
      const match = attrs.filter(p => p.name.text === name);
      const init = match.length === 1 && match[0].initializer;
      if (init && ts.isJsxExpression(init)) return init.expression;
    }
    const value = prop('value'), change = prop(native ? 'onChange' : 'onValueChange');
    const state = value && declaration(value);
    if (!change || !state || !ts.isBindingElement(state) || !ts.isArrayBindingPattern(state.parent)) continue;
    const setter = state.parent.elements[1], component = owner(tag);
    if (!component || stateFor(setter, component) !== state || !chooses(change, native, setter)) continue;
    const seed = state.parent.parent.initializer.arguments[0];
    if (seed && ts.isStringLiteralLike(seed) && seed.text && possibleOption(ts, element, native, prop('options'), seed.text))
      fields.set(setter, {state, seed, tag, component});
  }
  if (!fields.size) return;
  function hasReturn(node) {
    return ts.isReturnStatement(node) || (!ts.isFunctionLike(node) && ts.forEachChild(node, hasReturn));
  }
  function readGuard(node, response, effect) {
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.BarBarToken)
      return readGuard(node.left, response, effect) && readGuard(node.right, response, effect);
    if (ts.isPrefixUnaryExpression(node) && node.operator === ts.SyntaxKind.ExclamationToken)
      return member(node.operand, 'ok') && declaration(node.operand.expression) === response;
    const local = declaration(node);
    return local && owner(local) === effect;
  }
  for (const update of updates) {
    const field = fields.get(declaration(update.expression));
    if (!field) continue;
    const fn = update.arguments[0], previous = parameter(fn), branch = unwrap(fn.body);
    if (!previous || !ts.isConditionalExpression(branch) || declaration(branch.whenFalse) !== previous) continue;
    const test = unwrap(branch.condition);
    if (!ts.isBinaryExpression(test) || test.operatorToken.kind !== ts.SyntaxKind.EqualsEqualsEqualsToken ||
        declaration(test.left) !== previous || !ts.isStringLiteralLike(test.right) || test.right.text !== field.seed.text)
      continue;
    let value = unwrap(branch.whenTrue);
    if (ts.isBinaryExpression(value) && value.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken)
      value = unwrap(value.left);
    if (!ts.isPropertyAccessExpression(value) || !member(value.expression, 'data')) continue;

    const handler = owner(update), then = handler?.parent;
    if (!callback(handler) || !ts.isCallExpression(then) || then.arguments[0] !== handler ||
        !member(then.expression, 'then') || !readsApi(then.expression.expression)) continue;
    const response = parameter(handler);
    if (!response || declaration(value.expression.expression) !== response) continue;
    const effect = owner(then), hook = effect?.parent;
    if (!callback(effect) || !ts.isCallExpression(hook) || hook.arguments[0] !== effect ||
        !imported(hook.expression, 'useEffect', 'react') || owner(hook) !== field.component) continue;
    // A separate guard may suppress the read before the handler even exists.
    if (!ts.isBlock(effect.body) || !ts.isExpressionStatement(then.parent) || then.parent.parent !== effect.body ||
        effect.body.statements.some(s => s.end <= then.pos && hasReturn(s))) continue;
    const deps = hook.arguments[1];
    if (!deps || !ts.isArrayLiteralExpression(deps) || !deps.elements.some(d => declaration(d) === field.state)) continue;

    // A separate "untouched" guard can already distinguish initial load.
    // Only inspect direct statements, allowing response and list availability.
    let node = update.parent;
    if (!ts.isExpressionStatement(node)) continue;
    while (node !== handler.body) {
      const parent = node.parent;
      if (ts.isIfStatement(parent)) {
        const cond = parent.expression;
        if (parent.thenStatement !== node || !(member(cond, 'length') ||
            (member(cond, 'ok') && declaration(cond.expression) === response))) break;
      } else if (ts.isBlock(parent)) {
        const guarded = parent.statements.some(s => s.pos < node.pos && hasReturn(s) &&
          !(ts.isIfStatement(s) && readGuard(s.expression, response, effect)));
        if (guarded) break;
      } else break;
      node = parent;
    }
    if (node === handler.body) return {write:line(update), field:line(field.tag)};
  }
};
