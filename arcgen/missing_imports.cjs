// Bind application source without executing it or resolving external packages.
const fs = require('node:fs'), path = require('node:path');
const ts = require(require.resolve('typescript', {paths: [process.cwd()]}));
const {code, file, modules, peers = {}} = JSON.parse(fs.readFileSync(0, 'utf8'));
const filename = path.resolve(file);
const source = ts.createSourceFile(filename, code, ts.ScriptTarget.Latest, true);
// A script's declarations may be global to other files. Its first import changes that scope.
if (source.parseDiagnostics.length || !ts.isExternalModule(source)) {
  process.stdout.write(JSON.stringify(code)); return;
}

// Other app source can declare ambient globals. Do not replace those with helpers.
const sources = new Map([[filename, source]]);
function collect(folder) {
  if (!fs.existsSync(folder) || fs.lstatSync(folder).isSymbolicLink()) return;
  for (const entry of fs.readdirSync(folder, {withFileTypes: true})) {
    const full = path.join(folder, entry.name);
    if (entry.isSymbolicLink() || entry.name === 'node_modules') continue;
    if (entry.isDirectory()) collect(full);
    else if (entry.isFile() && /\.tsx?$/.test(entry.name) && full !== filename)
      sources.set(full, ts.createSourceFile(full, fs.readFileSync(full, 'utf8'), ts.ScriptTarget.Latest, true));
  }
}
const sourceRoot = path.resolve('frontend/src');
if (fs.existsSync(sourceRoot) && fs.realpathSync(sourceRoot) !== sourceRoot) {
  process.stdout.write(JSON.stringify(code)); return;
}
collect(sourceRoot);
// Module collection has not written this batch yet; retain its declared globals too.
for (const [name, text] of Object.entries(peers)) {
  const full = path.resolve(name);
  if (full.startsWith(sourceRoot + path.sep) && full !== filename && /\.tsx?$/.test(full))
    sources.set(full, ts.createSourceFile(full, text, ts.ScriptTarget.Latest, true));
}
const options = {noLib: true, noResolve: true, module: ts.ModuleKind.ESNext, jsx: ts.JsxEmit.Preserve};
const host = ts.createCompilerHost(options);
host.getSourceFile = name => sources.get(name);
const checker = ts.createProgram([...sources.keys()], options, host).getTypeChecker();
const known = new Set(Object.values(modules).flat()), needed = new Set(), written = new Set();
const flags = ts.SymbolFlags.Value | ts.SymbolFlags.Type | ts.SymbolFlags.Namespace | ts.SymbolFlags.Alias;
function unbound(node) {
  if (!ts.isIdentifier(node) || !known.has(node.text)) return false;
  const symbol = ts.isShorthandPropertyAssignment(node.parent) && node.parent.name === node
    ? checker.getShorthandAssignmentValueSymbol(node.parent) : checker.getSymbolAtLocation(node);
  return !symbol && !checker.resolveName(node.text, node, flags, false);
}
function unwrap(node) {
  while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
      || ts.isNonNullExpression(node) || ts.isTypeAssertionExpression(node) || ts.isSatisfiesExpression(node)))
    node = node.expression;
  return node;
}
function writes(target) {
  target = unwrap(target);
  if (!target) return;
  if (unbound(target)) written.add(target.text);
  else if (ts.isArrayLiteralExpression(target)) target.elements.forEach(writes);
  else if (ts.isObjectLiteralExpression(target)) target.properties.forEach(property => {
    if (ts.isShorthandPropertyAssignment(property)) writes(property.name);
    else if (ts.isPropertyAssignment(property)) writes(property.initializer);
    else if (ts.isSpreadAssignment(property)) writes(property.expression);
  });
  else if (ts.isSpreadElement(target)) writes(target.expression);
  else if (ts.isBinaryExpression(target) && target.operatorToken.kind === ts.SyntaxKind.EqualsToken) writes(target.left);
}
function use(node, kind) {
  node = unwrap(node);
  if (!node || !unbound(node)) return;
  const name = node.text;
  if (kind === 'text' ? name === 'uiText' : kind === 'jsx' ? /^[A-Z]/.test(name)
      : name !== 'uiText' && /^[a-z]/.test(name)) needed.add(name);
}
function visit(node) {
  if (ts.isCallExpression(node)) use(node.expression, 'call');
  else if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) use(node.tagName, 'jsx');
  else if (ts.isElementAccessExpression(node)) use(node.expression, 'text');
  if (ts.isBinaryExpression(node) && node.operatorToken.kind >= ts.SyntaxKind.FirstAssignment
      && node.operatorToken.kind <= ts.SyntaxKind.LastAssignment) writes(node.left);
  else if ((ts.isPrefixUnaryExpression(node) || ts.isPostfixUnaryExpression(node))
      && [ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(node.operator)) writes(node.operand);
  else if ((ts.isForOfStatement(node) || ts.isForInStatement(node))
      && !ts.isVariableDeclarationList(node.initializer)) writes(node.initializer);
  ts.forEachChild(node, visit);
}
visit(source);

const changes = [], additions = [];
for (const [module, symbols] of Object.entries(modules)) {
  const missing = symbols.filter(name => needed.has(name) && !written.has(name));
  if (!missing.length) continue;
  const existing = source.statements.find(statement => ts.isImportDeclaration(statement)
    && ts.isStringLiteral(statement.moduleSpecifier) && statement.moduleSpecifier.text === module
    && !statement.attributes && !statement.importClause?.isTypeOnly
    && statement.importClause?.namedBindings && ts.isNamedImports(statement.importClause.namedBindings));
  if (existing) {
    const bindings = existing.importClause.namedBindings;
    changes.push(bindings.elements.length
      ? [bindings.elements.at(-1).end, ', ' + missing.join(', ')]
      : [bindings.getStart(source) + 1, ' ' + missing.join(', ') + ' ']);
  } else additions.push('import { ' + missing.join(', ') + ' } from ' + JSON.stringify(module) + ';');
}
let result = code;
for (const [position, text] of changes.sort((a, b) => b[0] - a[0]))
  result = result.slice(0, position) + text + result.slice(position);
// Static imports are hoisted even here; original directives and comment attachment stay intact.
if (additions.length) result += '\n' + additions.join('\n') + '\n';
process.stdout.write(JSON.stringify(result));
