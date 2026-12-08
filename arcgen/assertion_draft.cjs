// Recognize executed synchronous checks of resolved browser values. This is
// assertion-presence evidence, not proof that the source outcome was covered.
module.exports = function synchronousAssertions(ts, file, {declaration, fixtureName, browserKind}) {
    const matchers = new Set(['toBe', 'toEqual', 'toStrictEqual', 'toContain', 'toContainEqual',
        'toHaveLength', 'toMatch', 'toMatchObject', 'toBeDefined', 'toBeUndefined', 'toBeNull',
        'toBeTruthy', 'toBeFalsy', 'toBeNaN', 'toBeGreaterThan', 'toBeGreaterThanOrEqual',
        'toBeLessThan', 'toBeLessThanOrEqual', 'toBeCloseTo']);
    const reads = {
        page: new Set(['title', 'url', 'isClosed']),
        locator: new Set(['count', 'textContent', 'innerText', 'inputValue', 'getAttribute',
            'isChecked', 'isDisabled', 'isEditable', 'isEnabled', 'isHidden', 'isVisible',
            'allTextContents', 'allInnerTexts']),
    };
    const overridden = new Set();
    function unwrap(node) {
        while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
                || ts.isNonNullExpression(node) || ts.isTypeAssertionExpression(node)
                || ts.isSatisfiesExpression(node))) node = node.expression;
        return node;
    }
    function writes(node) {
        node = unwrap(node);
        if (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) {
            if (browserKind(node.expression) === 'unknown') return;
            const name = ts.isPropertyAccessExpression(node) ? node.name.text
                : ts.isStringLiteralLike(node.argumentExpression) ? node.argumentExpression.text : '*';
            overridden.add(name);
        } else ts.forEachChild(node, writes);
    }
    function mutations(node) {
        if (ts.isBinaryExpression(node) && node.operatorToken.kind >= ts.SyntaxKind.FirstAssignment
                && node.operatorToken.kind <= ts.SyntaxKind.LastAssignment) writes(node.left);
        if (ts.isDeleteExpression(node)) writes(node.expression);
        ts.forEachChild(node, mutations);
    }
    mutations(file);
    // 0: unknown/possibly asynchronous, 1: ordinary literal, 2: observed value.
    function value(node, resolved = false, seen = new Set()) {
        node = unwrap(node);
        if (!node) return 0;
        if (ts.isAwaitExpression(node)) return value(node.expression, true, seen);
        if (ts.isLiteralExpression(node) || [ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword,
                ts.SyntaxKind.NullKeyword].includes(node.kind)) return 1;
        if (ts.isIdentifier(node)) {
            const decl = declaration(node);
            if (!decl || seen.has(decl) || !ts.isVariableDeclaration(decl)
                    || !(decl.parent.flags & ts.NodeFlags.Const)) return 0;
            seen.add(decl);
            return value(decl.initializer, resolved, seen);
        }
        if (ts.isPrefixUnaryExpression(node) && [ts.SyntaxKind.PlusToken, ts.SyntaxKind.MinusToken,
                ts.SyntaxKind.ExclamationToken, ts.SyntaxKind.TildeToken].includes(node.operator))
            return value(node.operand, false, seen);
        if (ts.isArrayLiteralExpression(node)) {
            const items = node.elements.map(item => value(item, false, new Set(seen)));
            return items.includes(0) ? 0 : Math.max(1, ...items);
        }
        if (!ts.isCallExpression(node) || node.questionDotToken || !ts.isPropertyAccessExpression(node.expression)
                || node.expression.questionDotToken) return 0;
        const owner = browserKind(node.expression.expression), name = node.expression.name.text;
        if (!reads[owner]?.has(name) || overridden.has(name) || overridden.has('*')) return 0;
        if (!resolved && !(owner === 'page' && ['url', 'isClosed'].includes(name))) return 0;
        return 2;
    }
    function fixtureExpect(node) {
        const decl = declaration(node);
        return fixtureName(node) === 'expect' && decl && !decl.isTypeOnly && !decl.parent.parent.isTypeOnly;
    }
    return function checked(node) {
        if (!ts.isCallExpression(node) || node.questionDotToken || !ts.isPropertyAccessExpression(node.expression)
                || node.expression.questionDotToken || !matchers.has(node.expression.name.text)) return false;
        let target = unwrap(node.expression.expression);
        while (target && ts.isPropertyAccessExpression(target) && target.name.text === 'not')
            target = unwrap(target.expression);
        if (!target || !ts.isCallExpression(target) || target.questionDotToken) return false;
        const root = unwrap(target.expression);
        const standard = fixtureExpect(root), soft = root && ts.isPropertyAccessExpression(root)
            && !root.questionDotToken && root.name.text === 'soft' && fixtureExpect(root.expression);
        if (!standard && !soft) return false; // poll and resolves/rejects still require await/return.
        const values = [value(target.arguments[0]), ...node.arguments.map(arg => value(arg))];
        return values.every(Boolean) && values.includes(2);
    };
};
