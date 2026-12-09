// Repair only absent out-of-source shared-library paths. Never evaluate generated code.
const fs = require('node:fs'), path = require('node:path');
const ts = require(require.resolve('typescript', {paths: [process.cwd()]}));
const {code, file} = JSON.parse(fs.readFileSync(0, 'utf8'));
const root = process.cwd(), filename = path.resolve(root, file), side = file.split('/')[0];
const source = ts.createSourceFile(filename, code, ts.ScriptTarget.Latest, false,
  file.endsWith('.tsx') ? ts.ScriptKind.TSX : ts.ScriptKind.TS);
const configPath = path.join(root, side, 'tsconfig.json');
let options = {moduleResolution: ts.ModuleResolutionKind.Bundler, module: ts.ModuleKind.ESNext};
if (ts.sys.fileExists(configPath)) {
  const config = ts.readConfigFile(configPath, ts.sys.readFile);
  if (config.error) { process.stdout.write(JSON.stringify(code)); return; }
  const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, path.dirname(configPath));
  if (parsed.errors.some(error => error.code !== 18003)) {
    process.stdout.write(JSON.stringify(code)); return;
  }
  options = parsed.options;
}
const permissive = {...options, module: ts.ModuleKind.ESNext,
  moduleResolution: ts.ModuleResolutionKind.Bundler, allowJs: true};
const sourceRoots = ['frontend/src', 'backend/src', 'frontend/public']
  .map(relative => path.join(root, relative) + path.sep);
const changes = [];
function fix(node) {
  if (!node || !ts.isStringLiteralLike(node)) return;
  const start = node.getStart(source), value = node.text;
  // Escaped spellings, subdirectories, assets and queries are not depth evidence.
  if (code.slice(start + 1, node.end - 1) !== value) return;
  const match = /^(?:\.{1,2}\/)+lib\/([A-Za-z_][\w-]*)(?:\.(?:js|jsx|ts|tsx))?$/.exec(value);
  if (!match) return;
  const original = path.resolve(path.dirname(filename), value);
  const withinApp = path.relative(root, original);
  if (withinApp === '..' || withinApp.startsWith('..' + path.sep) || path.isAbsolute(withinApp)) return;
  // A later write may supply a currently absent module anywhere in these roots.
  if (sourceRoots.some(root => original.startsWith(root))) return;
  if (ts.sys.fileExists(original) || ts.sys.directoryExists(original)
      || ts.resolveModuleName(value, filename, options, ts.sys).resolvedModule
      || ts.resolveModuleName(value, filename, permissive, ts.sys).resolvedModule) return;
  const target = path.join(root, side, 'src/lib', match[1]);
  if (!['.ts', '.tsx'].some(extension => ts.sys.fileExists(target + extension))) return;
  let relative = path.relative(path.dirname(filename), target).split(path.sep).join('/');
  if (!relative.startsWith('.')) relative = './' + relative;
  if (side === 'backend') relative += '.js';
  changes.push([start + 1, node.end - 1, relative]);
}
function visit(node) {
  if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) fix(node.moduleSpecifier);
  else if (ts.isExternalModuleReference(node)) fix(node.expression);
  else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword)
    fix(node.arguments[0]);
  else if (ts.isImportTypeNode(node) && ts.isLiteralTypeNode(node.argument)) fix(node.argument.literal);
  ts.forEachChild(node, visit);
}
if (!source.parseDiagnostics.length) visit(source);
let result = code;
for (const [start, end, replacement] of changes.sort((a, b) => b[0] - a[0]))
  result = result.slice(0, start) + replacement + result.slice(end);
process.stdout.write(JSON.stringify(result));
