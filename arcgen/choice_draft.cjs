// Reject a label-only native operation on a known single-choice field. This is
// test-author feedback, not a rewrite or evidence of an application's renderer.
module.exports = function choiceDraft(ts, file, {declaration, fixturePage, fixtureName}) {
    function unwrap(node) {
        while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
                || ts.isNonNullExpression(node))) node = node.expression;
        return node;
    }
    function constant(node, seen) {
        const decl = declaration(node);
        if (!decl || !ts.isVariableDeclaration(decl) || !ts.isIdentifier(decl.name)
                || !(decl.parent.flags & ts.NodeFlags.Const) || seen.has(decl)) return;
        seen.add(decl);
        return decl.initializer;
    }
    function resolved(node, seen = new Set()) {
        node = unwrap(node);
        if (node && ts.isIdentifier(node)) {
            const init = constant(node, seen);
            if (init) return resolved(init, seen);
        }
        if (node && ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)
                && node.expression.name.text === 'describe' && node.arguments.length === 1
                && ts.isStringLiteralLike(node.arguments[0])) return resolved(node.expression.expression, seen);
        return node;
    }
    // Preserve already-authored native evidence, even when reached through a
    // const alias. No conclusion about the application's actual tag is made here.
    function identity(node) {
        node = resolved(node);
        if (!node) return null;
        if (ts.isIdentifier(node)) return ['binding', declaration(node)?.pos ?? null, node.text];
        if (ts.isStringLiteralLike(node)) return ['text', node.text];
        if (ts.isPropertyAccessExpression(node)) return ['property', identity(node.expression), node.name.text];
        if (ts.isObjectLiteralExpression(node) && node.properties.every(ts.isPropertyAssignment))
            return ['object', node.properties.map(p => [ts.isIdentifier(p.name) || ts.isStringLiteralLike(p.name)
                ? p.name.text : p.name.getText(file), identity(p.initializer)]).sort()];
        return [node.kind, ...node.getChildren(file).map(identity)];
    }
    function nativeEvidence(node) {
        if (ts.isAwaitExpression(node) && ts.isCallExpression(node.expression)) {
            const call = node.expression, member = call.expression;
            if (ts.isPropertyAccessExpression(member) && member.name.text === 'toHaveJSProperty'
                    && call.arguments.length === 2 && call.arguments.every(ts.isStringLiteralLike)
                    && call.arguments[0].text === 'tagName' && call.arguments[1].text === 'SELECT'
                    && ts.isCallExpression(member.expression) && member.expression.arguments.length === 1
                    && fixtureName(member.expression.expression) === 'expect')
                return JSON.stringify(identity(member.expression.arguments[0]));
        }
    }
    function locator(node, seen = new Set()) {
        node = unwrap(node);
        if (!node) return false;
        if (ts.isIdentifier(node)) {
            if (fixturePage(declaration(node))) return true;
            const init = constant(node, seen);
            return init ? locator(init, seen) : false;
        }
        if (!ts.isCallExpression(node) || node.questionDotToken
                || !ts.isPropertyAccessExpression(node.expression) || node.expression.questionDotToken) return false;
        // Only these Playwright locator constructors preserve the known page root.
        return ['getByRole', 'getByLabel', 'getByText', 'locator', 'describe'].includes(node.expression.name.text)
            && locator(node.expression.expression, seen);
    }
    function combobox(node, seen = new Set()) {
        node = unwrap(node);
        if (!node) return false;
        if (ts.isIdentifier(node)) {
            const init = constant(node, seen);
            return init ? combobox(init, seen) : false;
        }
        if (!ts.isCallExpression(node) || node.questionDotToken
                || !ts.isPropertyAccessExpression(node.expression) || node.expression.questionDotToken) return false;
        const access = node.expression;
        if (access.name.text === 'describe' && node.arguments.length === 1
                && ts.isStringLiteralLike(node.arguments[0])) return combobox(access.expression, seen);
        const [role, opts] = node.arguments;
        if (access.name.text !== 'getByRole' || node.arguments.length !== 2
                || !ts.isStringLiteralLike(role) || role.text !== 'combobox'
                || !ts.isObjectLiteralExpression(opts) || !opts.properties.every(p =>
                    (ts.isPropertyAssignment(p) || ts.isShorthandPropertyAssignment(p))
                    && (ts.isIdentifier(p.name) || ts.isStringLiteralLike(p.name)))) return false;
        const names = opts.properties.filter(p => p.name.text === 'name');
        if (names.length !== 1) return false;
        const name = resolved(ts.isShorthandPropertyAssignment(names[0]) ? names[0].name : names[0].initializer);
        if (!name || ts.isStringLiteralLike(name) && !name.text
                || name.kind === ts.SyntaxKind.NullKeyword
                || ts.isIdentifier(name) && name.text === 'undefined' && !declaration(name)) return false;
        return locator(access.expression);
    }
    function labelOnlySelection(node) {
        if (!ts.isExpressionStatement(node) || !ts.isAwaitExpression(node.expression)) return false;
        const call = node.expression.expression;
        if (!ts.isCallExpression(call) || call.questionDotToken || call.arguments.length !== 1
                || !ts.isPropertyAccessExpression(call.expression) || call.expression.questionDotToken
                || call.expression.name.text !== 'selectOption') return false;
        const options = call.arguments[0];
        if (!ts.isObjectLiteralExpression(options) || options.properties.length !== 1) return false;
        const field = options.properties[0];
        return (ts.isPropertyAssignment(field) || ts.isShorthandPropertyAssignment(field))
            && (ts.isIdentifier(field.name) || ts.isStringLiteralLike(field.name)) && field.name.text === 'label'
            && combobox(call.expression.expression) ? JSON.stringify(identity(call.expression.expression)) : undefined;
    }
    return {labelOnlySelection, nativeEvidence};
};
