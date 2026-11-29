// Rewrite uses, not definitions: a shared counting helper can serve other collections.
module.exports = function namedCounts(ts, file, run, source, helpers, edits) {
    const {constant, declaration, exactName, fixtureName, literal, method} = helpers;
    const page = run.parameters[0]?.name;
    if (!page || !ts.isObjectBindingPattern(page)) return;
    const binding = page.elements.find(el => (el.propertyName || el.name).getText(file) === 'page');
    if (!binding) return;

    function singleReturn(call) {
        if (!call || !ts.isCallExpression(call) || call.arguments.length !== 1) return;
        const fn = declaration(call.expression);
        if (!fn || !ts.isFunctionDeclaration(fn) || fn.parameters.length !== 1
                || fn.parameters[0].initializer || !ts.isIdentifier(fn.parameters[0].name)
                || fn.body?.statements.length !== 1 || !ts.isReturnStatement(fn.body.statements[0])) return;
        return {param: fn.parameters[0], value: fn.body.statements[0].expression};
    }

    function isCollection(alias) {
        let region = constant(alias), owner = binding;
        if (!region) return false;
        // A pure local shorthand may return the source-bound collection on its page argument.
        const helper = singleReturn(region);
        if (helper) {
            if (declaration(region.arguments[0]) !== binding) return false;
            region = helper.value;
            owner = helper.param;
        }
        if (method(region, 'describe')) region = region.expression.expression;
        return method(region, 'getByRole') && declaration(region.expression.expression) === owner
            && literal(region.arguments[0]) === source.scopeRole && exactName(region.arguments[1]) === source.scope;
    }

    const reads = new Set();
    function visit(node) {
        if (ts.isAwaitExpression(node)) {
            const call = node.expression;
            const helper = singleReturn(call);
            if (helper?.value && /^(?:count(?:Records|Items|Rows)|(?:record|item|row)Count)$/i.test(call.expression.getText(file))
                    && isCollection(call.arguments[0])) {
                const count = ts.isAwaitExpression(helper.value) ? helper.value.expression : helper.value;
                const text = method(count, 'count') && !count.arguments.length && count.expression.expression;
                if (method(text, 'getByText') && declaration(text.expression.expression) === helper.param
                        && text.arguments.length === 1 && text.arguments[0].kind === ts.SyntaxKind.RegularExpressionLiteral) {
                    const pattern = text.arguments[0].getText(file);
                    // The entire regex must be the literal source prefix. Keep flags, wildcards,
                    // identity-specific patterns and checks of arbitrary visible prose unchanged.
                    if ([source.prefix, source.prefix.trimEnd() + '\\s'].some(p => pattern === '/^' + p + '/')) {
                        reads.add(call);
                    }
                }
            }
        }
        ts.forEachChild(node, visit);
    }
    visit(run.body);
    if (!reads.size || /\barcCaptureCount\b|\barcVerifyCount\d+\b/.test(file.text)) return;
    const fixture = file.statements.find(s => ts.isImportDeclaration(s)
        && s.moduleSpecifier.text === '../harness/acceptance_fixture.cjs'
        && s.importClause?.namedBindings && ts.isNamedImports(s.importClause.namedBindings));
    const pos = fixture?.importClause.namedBindings.elements[0]?.getStart(file);
    if (pos === undefined) return;
    for (const after of reads) {
        const assertion = after.parent.parent;
        if (!ts.isCallExpression(assertion) || assertion.arguments.length !== 1
                || fixtureName(assertion.expression) !== 'expect') continue;
        const compare = assertion.parent.parent;
        if (!(method(compare, 'toBe') || method(compare, 'toEqual')) || compare.arguments.length !== 1) continue;
        const expr = ts.isAwaitExpression(compare.parent) ? compare.parent : compare;
        if (!ts.isExpressionStatement(expr.parent)) continue;
        const saved = constant(compare.arguments[0]);
        const before = saved && ts.isAwaitExpression(saved) && saved.expression;
        if (!reads.has(before) || declaration(before.expression) !== declaration(after.expression)
                || declaration(before.arguments[0]) !== declaration(after.arguments[0])) continue;
        const statement = saved.parent.parent.parent;
        if (!ts.isVariableStatement(statement) || !ts.isBlock(statement.parent)
                || statement.declarationList.declarations.length !== 1) continue;
        const verify = 'arcVerifyCount' + statement.getStart(file);
        if (!edits.some(([start]) => start === pos)) edits.push([pos, pos, 'captureNamedCount as arcCaptureCount, ']);
        if (!edits.some(([start]) => start === statement.end)) {
            const args = [before.arguments[0].getText(file), JSON.stringify(source.roles), JSON.stringify(source.prefix)];
            edits.push([statement.end, statement.end, '\nconst ' + verify + ' = await arcCaptureCount(' + args.join(', ') + ');']);
        }
        edits.push([expr.getStart(file), expr.end, 'await ' + verify + '(' + after.parent.getText(file) + ', '
            + compare.arguments[0].getText(file) + ')']);
    }
};
