// Split a draft at actual top-level test declarations, without executing the module.
const fs = require('node:fs');
const ts = require(require.resolve('typescript', {paths: [process.cwd()]}));
const text = fs.readFileSync(0, 'utf8');
const file = ts.createSourceFile('draft.ts', text, ts.ScriptTarget.Latest, true);
const tests = [];
const names = new Set();
const imports = [];
let importsOnly = true;
const fixtureChecks = new Set(['expectExactText', 'expectTextToken', 'expectRecordSet', 'expectAcrossReload']);
function hasAssertion(node) {
    if (ts.isAwaitExpression(node) && ts.isCallExpression(node.expression)) {
        const fn = node.expression.expression;
        if (ts.isIdentifier(fn) && imports.some(([name, alias]) => alias === fn.text && fixtureChecks.has(name))) return true;
        if (ts.isPropertyAccessExpression(fn) && /^to[A-Z]/.test(fn.name.text)) {
            let target = fn.expression;
            while (ts.isPropertyAccessExpression(target)) target = target.expression;
            if (ts.isCallExpression(target) && ts.isIdentifier(target.expression)
                    && imports.some(([name, alias]) => name === 'expect' && alias === target.expression.text)) return true;
        }
    }
    return ts.forEachChild(node, hasAssertion);
}
if (file.parseDiagnostics.length) process.exit(1);
for (const statement of file.statements) {
    const call = ts.isExpressionStatement(statement) && statement.expression;
    if (call && ts.isCallExpression(call) && ts.isIdentifier(call.expression)
            && call.expression.text === 'test' && call.arguments.length >= 2
            && ts.isStringLiteralLike(call.arguments[0])) {
        const id = call.arguments[0].text.split(/\s/, 1)[0];
        if (!id || names.has(id)) process.exit(1);
        names.add(id);
        tests.push({id, start: statement.getStart(file), end: statement.end, checked: hasAssertion(call)});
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
process.stdout.write(JSON.stringify({header, bodies, imports, importsOnly, ranges, checked}));
