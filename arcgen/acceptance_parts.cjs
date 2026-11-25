// Split a draft at actual top-level test declarations, without executing the module.
const fs = require('node:fs');
const ts = require(require.resolve('typescript', {paths: [process.cwd()]}));
const text = fs.readFileSync(0, 'utf8');
const file = ts.createSourceFile('draft.ts', text, ts.ScriptTarget.Latest, true);
const tests = [];
const names = new Set();
const imports = [];
let importsOnly = true;
const fixtureChecks = new Set(['expectExactText', 'expectTextToken', 'expectRecordSet', 'expectNamedRecordSet', 'expectAcrossReload']);
if (file.parseDiagnostics.length) process.exit(1);
// Bind this source only. Local fixture aliases and helpers can be resolved without loading
// an app or executing any code. A shadowed expect and an uncalled helper supply no evidence.
const options = {noLib: true, noResolve: true};
const host = ts.createCompilerHost(options);
host.getSourceFile = name => name === file.fileName ? file : undefined;
const checker = ts.createProgram([file.fileName], options, host).getTypeChecker();
function declaration(node) {
    return ts.isIdentifier(node) ? checker.getSymbolAtLocation(node)?.declarations?.[0] : undefined;
}
function fixtureName(node) {
    const decl = declaration(node);
    if (decl && ts.isImportSpecifier(decl)
            && decl.parent.parent.parent.moduleSpecifier.text === '../harness/acceptance_fixture.cjs')
        return (decl.propertyName ?? decl.name).text;
}
function callback(node) {
    if (!node) return;
    if (ts.isIdentifier(node)) {
        const decl = declaration(node);
        node = decl && ts.isVariableDeclaration(decl) ? decl.initializer : decl;
    }
    if (node && (ts.isArrowFunction(node) || ts.isFunctionExpression(node) || ts.isFunctionDeclaration(node))) return node.body;
}
function evidence(body) {
    const titles = [], visited = new Set();
    let checked = false;
    function follow(node) {
        if (!node || visited.has(node)) return;
        visited.add(node);
        if (ts.isBlock(node)) walk(node);
        else { settled(node); walk(node); } // an expression-bodied callback returns its promise
    }
    function settled(node) {
        while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isNonNullExpression(node)))
            node = node.expression;
        if (!node || !ts.isCallExpression(node)) return;
        const fn = node.expression;
        if (fixtureChecks.has(fixtureName(fn))) checked = true;
        if (ts.isPropertyAccessExpression(fn)) {
            if (ts.isIdentifier(fn.expression) && fn.expression.text === 'Promise' && !declaration(fn.expression)
                    && fn.name.text === 'all' && node.arguments[0] && ts.isArrayLiteralExpression(node.arguments[0]))
                for (const item of node.arguments[0].elements) settled(item);
            if (fixtureName(fn.expression) === 'test' && fn.name.text === 'step') {
                const [title, run] = node.arguments;
                if (title && ts.isStringLiteralLike(title)) titles.push(title.text);
                follow(callback(run));
            }
            if (/^to[A-Z]/.test(fn.name.text)) {
                let target = fn.expression;
                while (ts.isPropertyAccessExpression(target) && ['not','resolves','rejects'].includes(target.name.text))
                    target = target.expression;
                if (ts.isCallExpression(target)) {
                    const root = target.expression;
                    if (fixtureName(root) === 'expect' || (ts.isPropertyAccessExpression(root)
                            && ['soft','poll'].includes(root.name.text) && fixtureName(root.expression) === 'expect')) checked = true;
                }
            }
        } else {
            follow(callback(fn));
        }
    }
    function walk(node) {
        if (ts.isFunctionLike(node)) return;
        if (ts.isBlock(node)) {
            for (const statement of node.statements) {
                walk(statement);
                if (ts.isThrowStatement(statement) || ts.isReturnStatement(statement)) break;
            }
            return;
        }
        if (ts.isIfStatement(node) && [ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword].includes(node.expression.kind)) {
            const branch = node.expression.kind === ts.SyntaxKind.TrueKeyword ? node.thenStatement : node.elseStatement;
            if (branch) walk(branch);
            return;
        }
        if (ts.isAwaitExpression(node) || ts.isReturnStatement(node)) settled(node.expression);
        ts.forEachChild(node, walk);
    }
    follow(body);
    return {checked, titles};
}
for (const statement of file.statements) {
    const call = ts.isExpressionStatement(statement) && statement.expression;
    if (call && ts.isCallExpression(call) && ts.isIdentifier(call.expression)
            && call.expression.text === 'test' && call.arguments.length >= 2
            && ts.isStringLiteralLike(call.arguments[0])) {
        const id = call.arguments[0].text.split(/\s/, 1)[0];
        if (!id || names.has(id)) process.exit(1);
        names.add(id);
        tests.push({id, start: statement.getStart(file), end: statement.end,
            ...evidence(callback(call.arguments[call.arguments.length - 1]))});
    } else if (tests.length) {
        // Shared code between tests has no unambiguous owner.
        process.exit(1);
    } else if (ts.isImportDeclaration(statement)
            && statement.moduleSpecifier.text === '../harness/acceptance_fixture.cjs'
            && !statement.importClause?.name && statement.importClause?.namedBindings
            && ts.isNamedImports(statement.importClause.namedBindings) && !statement.importClause.isTypeOnly) {
        for (const entry of statement.importClause.namedBindings.elements) {
            if (!entry.isTypeOnly) imports.push([entry.propertyName?.text ?? entry.name.text, entry.name.text]);
        }
    } else {
        importsOnly = false;
    }
}
if (!tests.length) process.exit(1);
const header = text.slice(0, tests[0].start);
const bodies = tests.map(({id, start}, i) => [id, text.slice(start, tests[i + 1]?.start ?? text.length)]);
function point(offset) {
    const p = file.getLineAndCharacterOfPosition(offset);
    return [p.line + 1, p.character + 1];
}
const ranges = tests.map(({id, start, end}) => [id, point(start), point(end)]);
const checked = tests.filter(test => test.checked).map(test => test.id);
const steps = Object.fromEntries(tests.map(({id, titles}) => [id, titles]));
process.stdout.write(JSON.stringify({header, bodies, imports, importsOnly, ranges, checked, steps}));
