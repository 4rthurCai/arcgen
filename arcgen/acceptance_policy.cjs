// Source-only author checks: inert text is not a call; this is not a JS sandbox.
module.exports = function acceptancePolicy(ts, file, {declaration, fixtureName, fixtureChecks}) {
    const found = [];
    const properties = new Set(['request', 'evaluate', 'waitForTimeout', 'setTimeout']);
    const controls = new Set(['skip', 'fixme', 'only', 'fail', 'setTimeout']);
    const dynamic = new Set(['require', 'fetch', 'eval', 'Function', 'setTimeout', 'setInterval']);
    const matchers = new Set(('toBe toEqual toStrictEqual toContain toContainEqual toHaveLength '
        + 'toMatch toMatchObject toBeDefined toBeUndefined toBeNull toBeTruthy toBeFalsy toBeNaN '
        + 'toBeGreaterThan toBeGreaterThanOrEqual toBeLessThan toBeLessThanOrEqual toBeCloseTo '
        + 'toBeInstanceOf toThrow toThrowError toBeAttached toBeChecked toBeDisabled toBeEditable '
        + 'toBeEmpty toBeEnabled toBeFocused toBeHidden toBeInViewport toBeVisible toContainClass '
        + 'toContainText toHaveAccessibleDescription toHaveAccessibleErrorMessage toHaveAccessibleName '
        + 'toHaveAttribute toHaveClass toHaveCount toHaveCSS toHaveId toHaveJSProperty toHaveRole '
        + 'toHaveText toHaveValue toHaveValues toHaveTitle toHaveURL').split(' '));
    function unwrap(node) {
        while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
                || ts.isNonNullExpression(node) || ts.isTypeAssertionExpression(node)
                || ts.isSatisfiesExpression(node))) node = node.expression;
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
    function hardAssertion(node) {
        node = unwrap(node);
        if (!node || !ts.isCallExpression(node) || node.questionDotToken) return false;
        const fn = unwrap(node.expression);
        if (fixtureChecks.has(fixtureName(fn))) return true;
        if (!matchers.has(member(fn)) || fn.questionDotToken) return false;
        let target = unwrap(fn.expression);
        while (target && ['not', 'resolves', 'rejects'].includes(member(target)))
            target = unwrap(target.expression);
        if (!target || !ts.isCallExpression(target) || target.questionDotToken) return false;
        const root = unwrap(target.expression);
        // Soft assertions already record the failure even when their promise resolves.
        return fixtureName(root) === 'expect' || member(root) === 'poll'
            && !root.questionDotToken && fixtureName(unwrap(root.expression)) === 'expect';
    }
    function literalDead(node) {
        for (let child = node, p = node.parent; p; child = p, p = p.parent) {
            if (ts.isFunctionLike(p)) break;
            if (ts.isIfStatement(p) && (unwrap(p.expression).kind === ts.SyntaxKind.FalseKeyword && child === p.thenStatement
                    || unwrap(p.expression).kind === ts.SyntaxKind.TrueKeyword && child === p.elseStatement)) return true;
            if (ts.isWhileStatement(p) && unwrap(p.expression).kind === ts.SyntaxKind.FalseKeyword
                    || ts.isForStatement(p) && unwrap(p.condition)?.kind === ts.SyntaxKind.FalseKeyword) return true;
        }
        return false;
    }
    function emptyHandler(node) {
        if (literalDead(node)) return null;
        let handler = null;
        for (let child = node, p = node.parent; p; child = p, p = p.parent) {
            if (ts.isFunctionLike(p)) return handler;
            if (ts.isTryStatement(p)) {
                // A finally block or another handler can change exception propagation.
                if (p.finallyBlock) return null;
                if (!handler && child === p.tryBlock && p.catchClause) {
                    const statements = p.tryBlock.statements.filter(s => !ts.isEmptyStatement(s));
                    if (statements.length === 1 && ts.isExpressionStatement(statements[0])
                        && unwrap(statements[0].expression) === node
                        && p.catchClause.block.statements.every(ts.isEmptyStatement)) handler = p.catchClause;
                    else return null;
                }
            }
        }
        return null;
    }
    function fixtureCallback(fn) {
        if (!fn || !(ts.isArrowFunction(fn) || ts.isFunctionExpression(fn))) return false;
        const call = fn.parent;
        if (!ts.isCallExpression(call) || call.arguments.at(-1) !== fn) return false;
        if (fixtureName(unwrap(call.expression)) === 'test') return true;
        const step = unwrap(call.expression);
        const visit = ['withDirectVisit', 'withFreshSession'].includes(fixtureName(step))
            && call.arguments.length === 2 && !call.questionDotToken;
        if (!visit && (member(step) !== 'step' || fixtureName(unwrap(step.expression)) !== 'test')) return false;
        if (literalDead(call)) return false;
        let expression = call;
        while (ts.isParenthesizedExpression(expression.parent) || ts.isAsExpression(expression.parent)
                || ts.isNonNullExpression(expression.parent) || ts.isTypeAssertionExpression(expression.parent)
                || ts.isSatisfiesExpression(expression.parent)) expression = expression.parent;
        if (!ts.isAwaitExpression(expression.parent) && !ts.isReturnStatement(expression.parent)) return false;
        return fixtureCallback(ts.findAncestor(call.parent, ts.isFunctionLike));
    }
    function visit(node) {
        if (ts.isTypeNode(node)) return;
        // Only literal test callbacks and their directly awaited/returned steps or visits.
        // Unknown helper reachability and success-path bookkeeping stay unchanged.
        if (ts.isAwaitExpression(node) && hardAssertion(node.expression)) {
            const handler = emptyHandler(node);
            if (handler && fixtureCallback(ts.findAncestor(node.parent, ts.isFunctionLike)))
                add(node, 'empty catch discards an awaited hard fixture assertion');
        }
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
