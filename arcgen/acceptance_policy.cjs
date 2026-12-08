// Source-only author checks: inert text is not a call; this is not a JS sandbox.
module.exports = function acceptancePolicy(ts, file, {declaration, fixtureName}) {
    const found = [];
    const properties = new Set(['request', 'evaluate', 'waitForTimeout', 'setTimeout']);
    const controls = new Set(['skip', 'fixme', 'only', 'fail', 'setTimeout']);
    const dynamic = new Set(['require', 'fetch', 'eval', 'Function', 'setTimeout', 'setInterval']);
    function unwrap(node) {
        while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
                || ts.isNonNullExpression(node) || ts.isTypeAssertionExpression(node))) node = node.expression;
        return node;
    }
    function member(node) {
        if (ts.isPropertyAccessExpression(node)) return node.name.text;
        if (ts.isElementAccessExpression(node) && ts.isStringLiteralLike(node.argumentExpression))
            return node.argumentExpression.text;
    }
    function testReceiver(node) {
        node = unwrap(node);
        if (!node) return false;
        if (fixtureName(node) === 'test' || ts.isIdentifier(node) && node.text === 'test'
                || member(node) === 'test') return true;
        return member(node) === 'describe' && testReceiver(node.expression);
    }
    function add(node, label) {
        found.push({start: Array.from(file.text.slice(0, node.getStart(file))).length,
            end: Array.from(file.text.slice(0, node.end)).length, label});
    }
    function visit(node) {
        if (ts.isTypeNode(node)) return;
        // These dynamic-code sinks must not gain permission by moving calls into strings.
        if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
            const fn = unwrap(node.expression);
            if (fn?.kind === ts.SyntaxKind.ImportKeyword) add(node, 'import(');
            else if (fn) {
                const name = ts.isIdentifier(fn) ? fn.text : member(fn);
                // Preserve the old guard's obj.fetch()/obj.eval()/obj.require() checks too.
                if ((ts.isIdentifier(fn) && dynamic.has(name))
                        || ['require', 'fetch', 'eval', 'import', 'Function'].includes(name)) add(node, name + '(');
            }
        }
        if (ts.isIdentifier(node) && dynamic.has(node.text) && !declaration(node)) {
            const parent = node.parent;
            const propertyName = (ts.isPropertyAccessExpression(parent) || ts.isPropertyAssignment(parent)
                || ts.isMethodDeclaration(parent)) && parent.name === node;
            if (!propertyName) add(node, node.text);
        }
        let receiver, name;
        if (ts.isPropertyAccessExpression(node)) {
            receiver = unwrap(node.expression);
            name = node.name.text;
        } else if (ts.isElementAccessExpression(node) && ts.isStringLiteralLike(node.argumentExpression)) {
            receiver = unwrap(node.expression);
            name = node.argumentExpression.text;
        }
        if (receiver) {
            const test = testReceiver(receiver);
            if (test && controls.has(name)) add(node, 'test.' + name);
            else if (properties.has(name)) add(node, '.' + name);
            else if (ts.isIdentifier(receiver) && ['globalThis', 'window', 'global'].includes(receiver.text)
                    && dynamic.has(name)) add(node, '.' + name);
        }
        // forEachChild traverses ${expressions}, but does not interpret literal text or comments.
        ts.forEachChild(node, visit);
    }
    visit(file);
    return found;
};
