// Vite transpiles unresolved value names successfully. Type-only references disappear at build time.
const path = require('node:path');
const eventLifetime = require('./event_lifetime.cjs');
const [root, ...requested] = process.argv.slice(2);
const ts = require(path.join(root, 'node_modules/typescript'));
function frontendProject() {
  const configPath = path.join(root, 'frontend/tsconfig.json');
  const {config, error} = ts.readConfigFile(configPath, ts.sys.readFile);
  if (error) process.exit(1);
  return ts.parseJsonConfigFileContent(config, ts.sys, path.dirname(configPath));
}
const testModule = requested[0] === '--test-module';
const listenerReview = requested[0] === '--listener-review';
const project = testModule
  ? {fileNames: [path.resolve(requested[1])], options: {module: ts.ModuleKind.Node16,
      target: ts.ScriptTarget.ES2022, skipLibCheck: true, allowJs: true}}
  : frontendProject();
const program = ts.createProgram(project.fileNames, project.options);
const testValues = testModule ? require('./test_values.cjs')(ts, program.getTypeChecker()) : null;
const selected = requested.length && !testModule
  ? (listenerReview ? requested.slice(1) : requested).map(p => path.resolve(root, p)) : project.fileNames;
if (listenerReview) {
  const review = require('./event_subscription.cjs');
  const findings = selected.flatMap(filename => {
    const source = program.getSourceFile(filename);
    return !source || source.isDeclarationFile ? [] : review(ts, source, program.getTypeChecker())
      .map(issue => ({...issue, path: path.relative(root, filename)}));
  });
  console.log(JSON.stringify(findings));
  process.exit(0); // Never combine advisory findings with the runtime-name stop gate.
}
const unresolved = new Set([2304, 2552, 18004, 2693, 1361]);
function unknownBrowserLookup(issue, token) {
  if (!testModule || ![2339, 2551].includes(issue.code) || !ts.isIdentifier(token)
      || !/^getBy[A-Z]/.test(token.text)) return false;
  const access = token.parent;
  if (!ts.isPropertyAccessExpression(access) || access.name !== token
      || !ts.isCallExpression(access.parent) || access.parent.expression !== access
      || access.parent.questionDotToken) return false;
  // The JS fixture extends the installed Playwright test. Match its inferred
  // browser handle, including through aliases, without imposing types on app helpers.
  const symbol = program.getTypeChecker().getTypeAtLocation(access.expression).getSymbol();
  return ['Page', 'Locator'].includes(symbol?.getName()) && symbol.declarations.some(decl =>
    decl.getSourceFile().fileName.includes('/playwright-core/types/'));
}
let shown = 0;
for (const filename of selected) {
  const source = program.getSourceFile(filename);
  if (!source || source.isDeclarationFile) continue;
  const diagnostics = program.getSemanticDiagnostics(source);
  for (const issue of diagnostics) {
    if (issue.start === undefined) continue;
    const token = ts.getTokenAtPosition(source, issue.start);
    const access = token.parent;
    const unknownPromiseMember = testModule && [2339, 2551].includes(issue.code)
      && ts.isPropertyAccessExpression(access) && access.name === token
      && testValues.promiseValue(access.expression);
    if (!unresolved.has(issue.code) && !unknownBrowserLookup(issue, token) && !unknownPromiseMember) continue;
    if (ts.findAncestor(token, ts.isTypeNode) || ts.isTypeOfExpression(token.parent)) continue;
    const pos = source.getLineAndCharacterOfPosition(issue.start);
    const location = testModule ? '(' + (pos.line + 1) + ',' + (pos.character + 1) + '): error '
      : ':' + (pos.line + 1) + ' ';
    console.log(path.relative(root, filename) + location + 'TS' + issue.code + (testModule ? ': ' : ' ')
      + ts.flattenDiagnosticMessageText(issue.messageText, ' '));
    if (++shown === 6 && !testModule) process.exit(0);
  }
  if (testModule) for (const issue of [
    ...testValues.matcherIssues(source), ...testValues.fixtureImportCalls(source, diagnostics)
  ]) {
    const pos = source.getLineAndCharacterOfPosition(issue.start);
    console.log(path.relative(root, filename) + '(' + (pos.line + 1) + ',' + (pos.character + 1)
      + '): error TS' + (issue.code || 90001) + ': ' + issue.message);
  }
  if (!testModule) for (const issue of eventLifetime(ts, source, program.getTypeChecker())) {
    console.log(path.relative(root, filename) + ':' + issue.line + ' ' + issue.message);
    if (++shown === 6) process.exit(0);
  }
}
