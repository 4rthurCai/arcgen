// Vite transpiles unresolved value names successfully. Type-only references disappear at build time.
const path = require('node:path');
const [root, ...requested] = process.argv.slice(2);
const ts = require(path.join(root, 'node_modules/typescript'));
function frontendProject() {
  const configPath = path.join(root, 'frontend/tsconfig.json');
  const {config, error} = ts.readConfigFile(configPath, ts.sys.readFile);
  if (error) process.exit(1);
  return ts.parseJsonConfigFileContent(config, ts.sys, path.dirname(configPath));
}
const testModule = requested[0] === '--test-module';
const project = testModule
  ? {fileNames: [path.resolve(requested[1])], options: {module: ts.ModuleKind.Node16,
      target: ts.ScriptTarget.ES2022, skipLibCheck: true}}
  : frontendProject();
const program = ts.createProgram(project.fileNames, project.options);
const selected = requested.length && !testModule ? requested.map(p => path.resolve(root, p)) : project.fileNames;
const unresolved = new Set([2304, 2552, 18004, 2693, 1361]);
let shown = 0;
for (const filename of selected) {
  const source = program.getSourceFile(filename);
  if (!source || source.isDeclarationFile) continue;
  for (const issue of program.getSemanticDiagnostics(source)) {
    if (!unresolved.has(issue.code) || issue.start === undefined) continue;
    const token = ts.getTokenAtPosition(source, issue.start);
    if (ts.findAncestor(token, ts.isTypeNode) || ts.isTypeOfExpression(token.parent)) continue;
    const pos = source.getLineAndCharacterOfPosition(issue.start);
    const location = testModule ? '(' + (pos.line + 1) + ',' + (pos.character + 1) + '): error '
      : ':' + (pos.line + 1) + ' ';
    console.log(path.relative(root, filename) + location + 'TS' + issue.code + (testModule ? ': ' : ' ')
      + ts.flattenDiagnosticMessageText(issue.messageText, ' '));
    if (++shown === 6 && !testModule) process.exit(0);
  }
}
