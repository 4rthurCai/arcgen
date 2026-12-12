// Source evidence only. A loading guard, a keyed parent or an invariant read
// can make every transition safe. Do not infer current access from the JSX.
const path = require('node:path');

function readBindings(ts, file, checker, root) {
  const declaration = id => ts.isIdentifier(id) ? checker.getSymbolAtLocation(id)?.valueDeclaration : undefined;
  function imported(id, name, module) {
    if (!ts.isIdentifier(id)) return false;
    const binding = checker.getSymbolAtLocation(id)?.declarations?.[0];
    if (!binding || !ts.isImportSpecifier(binding) || binding.isTypeOnly ||
        (binding.propertyName || binding.name).text !== name || binding.parent.parent.isTypeOnly) return false;
    const specifier = binding.parent.parent.parent.moduleSpecifier;
    if (!ts.isStringLiteral(specifier)) return false;
    if (module === 'react') return specifier.text === 'react';
    return specifier.text.startsWith('.') &&
      path.resolve(path.dirname(file.fileName), specifier.text) === path.join(root, 'frontend/src/lib', module);
  }
  const member = (node, name) => ts.isPropertyAccessExpression(node) && node.name.text === name;
  const callback = node => node && (ts.isArrowFunction(node) || ts.isFunctionExpression(node));
  const owner = node => ts.findAncestor(node.parent, ts.isFunctionLike);
  function initializer(id) {
    const binding = declaration(id);
    return binding && ts.isVariableDeclaration(binding) ? binding.initializer : undefined;
  }
  function scope(dep) {
    if (ts.isPropertyAccessExpression(dep) && ts.isIdentifier(dep.expression)) return true;
    let value = initializer(dep);
    if (value && ts.isBinaryExpression(value) &&
        [ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken].includes(value.operatorToken.kind))
      value = value.left;
    if (!value || !ts.isCallExpression(value) || !member(value.expression, 'get')) return false;
    const query = initializer(value.expression.expression);
    return query && ts.isCallExpression(query) && imported(query.expression, 'useSearchParams', 'router');
  }
  // Bind a setter only to its own destructured useState pair in this component.
  function stateFor(setter, component) {
    if (!setter || !ts.isBindingElement(setter) || !ts.isArrayBindingPattern(setter.parent)) return;
    const [state, write] = setter.parent.elements;
    const init = setter.parent.parent.initializer;
    if (write === setter && ts.isBindingElement(state) && ts.isIdentifier(state.name) && owner(setter) === component &&
        init && ts.isCallExpression(init) && imported(init.expression, 'useState', 'react')) return state;
  }
  function readsApi(call) {
    if (!ts.isCallExpression(call) || !imported(call.expression, 'api', 'api') ||
        call.arguments.some(ts.isSpreadElement)) return false;
    if (call.arguments.length === 1) return true; // api(path)
    if (call.arguments.length !== 2) return false;
    const [first, options] = call.arguments;
    const get = value => ts.isStringLiteralLike(value) && value.text.toUpperCase() === 'GET';
    // The client selects api(method, path) by typeof the second argument.
    if (!ts.isObjectLiteralExpression(options))
      return get(first) && (checker.getTypeAtLocation(options).flags & ts.TypeFlags.StringLike) !== 0;
    // A dynamic method or spread can turn a default read into a write.
    return options.properties.every(field => {
      if (ts.isSpreadAssignment(field) || ts.isComputedPropertyName(field.name) ||
          field.name.text === '__proto__') return false;
      return field.name.text !== 'method' || (ts.isPropertyAssignment(field) && get(field.initializer));
    });
  }

  return {declaration, imported, member, callback, owner, scope, stateFor, readsApi};
}

module.exports = function readLinks(ts, file, checker, root, seen) {
  if (file.parseDiagnostics.length) return [];
  const {declaration, imported, member, callback, owner, scope, stateFor, readsApi} = readBindings(ts, file, checker, root);
  const visit = (node, action) => {
    action(node);
    ts.forEachChild(node, child => visit(child, action));
  };
  const reads = new Map(), links = [];
  visit(file, node => {
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      const tag = node.tagName;
      const native = ts.isIdentifier(tag) && tag.text === 'a';
      if (!native && !imported(tag, 'Link', 'router')) return;
      // Link spreads anchor props after href={to}. Unknown spreads may supply
      // href even before an explicit to, but a later explicit href wins.
      const fields = node.attributes.properties;
      const href = fields.findLast(p => ts.isJsxSpreadAttribute(p) || p.name.text === 'href');
      const field = href || (!native && fields.findLast(p => p.name.text === 'to'));
      if (field?.initializer && ts.isJsxExpression(field.initializer)) links.push(field.initializer);
    }
    if (!ts.isCallExpression(node) || !imported(node.expression, 'useEffect', 'react')) return;
    const [effect, deps] = node.arguments;
    if (!callback(effect) || !deps || !ts.isArrayLiteralExpression(deps)) return;
    const dep = deps.elements.find(scope);
    if (!dep) return;
    const component = owner(node);
    if (!component) return;
    const updated = new Set(), other = new Set();
    visit(effect.body, call => {
      if (!ts.isCallExpression(call) || !ts.isIdentifier(call.expression)) return;
      const state = stateFor(declaration(call.expression), component);
      if (!state) return;
      const handler = owner(call);
      const then = handler?.parent;
      if (callback(handler) && ts.isCallExpression(then) && then.arguments[0] === handler &&
          member(then.expression, 'then') && owner(then) === effect) {
        if (readsApi(then.expression.expression)) {
          updated.add(state);
          return;
        }
      }
      other.add(state);
    });
    for (const state of updated) if (!other.has(state)) reads.set(state, dep);
  });
  if (!reads.size) return [];
  const findings = new Map();
  for (const link of links) {
    visit(link, id => {
      if (!ts.isIdentifier(id)) return;
      let binding = declaration(id);
      let sink = 'direct';
      // A row belongs to the collection only in its own map callback.
      if (binding && ts.isParameter(binding) && callback(binding.parent) && binding.parent.parameters[0] === binding) {
        const map = binding.parent.parent;
        if (ts.isCallExpression(map) && map.arguments[0] === binding.parent && member(map.expression, 'map')) {
          binding = declaration(map.expression.expression);
          sink = 'row';
        }
      }
      if (!reads.has(binding) || seen.has(sink) || findings.has(sink)) return;
      const line = node => file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1;
      const dep = reads.get(binding);
      const key = ts.isIdentifier(dep) ? dep.text
        : dep.expression.text + (dep.questionDotToken ? '?.' : '.') + dep.name.text;
      findings.set(sink, {kind:sink, line:line(dep), link:line(link), state:binding.name.text.slice(0, 60),
        key:key.slice(0, 80)});
    });
    if (seen.size + findings.size === 2) break;
  }
  return [...findings.values()];
};

module.exports.readBindings = readBindings;
