// A function in literal event data cannot cross Playwright's argument serializer.
// This is bounded call-site evidence, not a general serializability/type checker.
module.exports = function eventDraft(ts, file, {declaration, fixtureName, browserKind}) {
    const changed = new Set();
    let replaced = false;
    function write(node) {
        node = unwrap(node);
        if (ts.isIdentifier(node)) changed.add(declaration(node));
        else if (ts.isPropertyAccessExpression(node)) {
            if (node.name.text === 'dispatchEvent') replaced = true;
        } else if (ts.isElementAccessExpression(node)) {
            if (!ts.isStringLiteralLike(node.argumentExpression) || node.argumentExpression.text === 'dispatchEvent') replaced = true;
        } else if (ts.isPropertyAssignment(node)) write(node.initializer);
        else if (ts.isShorthandPropertyAssignment(node)) write(node.name);
        else if (ts.isBinaryExpression(node)) write(node.left);
        else ts.forEachChild(node, write);
    }
    function mutations(node) {
        if (ts.isBinaryExpression(node) && node.operatorToken.kind >= ts.SyntaxKind.FirstAssignment
                && node.operatorToken.kind <= ts.SyntaxKind.LastAssignment) write(node.left);
        if ((ts.isPrefixUnaryExpression(node) || ts.isPostfixUnaryExpression(node))
                && [ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(node.operator)) write(node.operand);
        ts.forEachChild(node, mutations);
    }
    mutations(file);
    function unwrap(node) {
        while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
                || ts.isNonNullExpression(node) || ts.isTypeAssertionExpression(node)
                || ts.isSatisfiesExpression(node))) node = node.expression;
        return node;
    }
    function callable(node, seen = new Set()) {
        node = unwrap(node);
        if (node && ts.isIdentifier(node)) {
            const decl = declaration(node);
            if (!decl || seen.has(decl) || changed.has(decl)) return;
            seen.add(decl);
            if (ts.isVariableDeclaration(decl)) {
                if (!(decl.parent.flags & ts.NodeFlags.Const)) return;
                return callable(decl.initializer, seen);
            }
            node = decl;
        }
        if (node && (ts.isFunctionDeclaration(node) || ts.isArrowFunction(node) || ts.isFunctionExpression(node))) return node;
    }
    function functionValue(node, path = 'eventInit') {
        node = unwrap(node);
        if (!node) return;
        if (ts.isArrowFunction(node) || ts.isFunctionExpression(node)) return path;
        if (ts.isArrayLiteralExpression(node)) {
            for (const [i, item] of node.elements.entries()) {
                if (ts.isSpreadElement(item)) continue;
                const found = functionValue(item, path + '[' + i + ']');
                if (found) return found;
            }
        }
        if (!ts.isObjectLiteralExpression(node)) return;
        // Unknown spreads/computed keys may overwrite an earlier function. Do not
        // inspect callbacks executed to construct data, getters or opaque handles.
        if (node.properties.some(p => ts.isSpreadAssignment(p) || ts.isComputedPropertyName(p.name)
                || ts.isGetAccessorDeclaration(p) || ts.isSetAccessorDeclaration(p))) return;
        const final = new Map();
        for (const prop of node.properties) {
            if (!prop.name || !(ts.isIdentifier(prop.name) || ts.isStringLiteralLike(prop.name)
                    || ts.isNumericLiteral(prop.name))) return;
            final.set(prop.name.text, prop);
        }
        for (const [name, prop] of final) {
            if (name === '__proto__') continue;
            const field = path + '.' + name.slice(0, 80);
            if (ts.isMethodDeclaration(prop)) return field;
            const found = ts.isPropertyAssignment(prop) && functionValue(prop.initializer, field);
            if (found) return found;
        }
    }
    return function review(body) {
        if (replaced) return [];
        const issues = [], reported = new Set(), visited = new Map();
        let frames = 0;
        const kind = (node, bindings) => browserKind(node, new Set(), bindings);
        function follow(fn, args, outer, fresh = false) {
            if (!fn?.body) return;
            const bindings = new Map(outer);
            for (const [i, param] of fn.parameters.entries()) {
                if (!ts.isIdentifier(param.name) || param.dotDotDotToken || param.initializer) return;
                bindings.set(param, fresh && i === 0 ? 'page' : kind(args[i], outer));
            }
            inspect(fn.body, bindings);
        }
        function settled(value, bindings) {
            const node = unwrap(value);
            if (!node || !ts.isCallExpression(node) || node.questionDotToken || node.arguments.some(ts.isSpreadElement)) return;
            const fn = unwrap(node.expression);
            if (ts.isPropertyAccessExpression(fn) && !fn.questionDotToken) {
                const receiver = kind(fn.expression, bindings);
                if (fn.name.text === 'dispatchEvent' && ['page', 'locator'].includes(receiver)) {
                    const slot = receiver === 'page' ? 2 : 1;
                    const path = functionValue(node.arguments[slot]);
                    if (path && !reported.has(node)) {
                        reported.add(node);
                        const point = file.getLineAndCharacterOfPosition(node.getStart(file));
                        const event = node.arguments[slot - 1];
                        issues.push({line:point.line + 1, column:point.character + 1, path,
                            event: event && ts.isStringLiteralLike(event) ? event.text : null});
                    }
                }
                if (fixtureName(fn.expression) === 'test' && fn.name.text === 'step')
                    follow(callable(node.arguments[1]), [], bindings);
            } else if (fixtureName(fn) === 'withFreshSession' && kind(node.arguments[0], bindings) === 'page') {
                follow(callable(node.arguments[1]), [], bindings, true);
            } else {
                follow(callable(fn), node.arguments, bindings);
            }
        }
        function walk(node, bindings) {
            if (ts.isFunctionLike(node) || ts.isTryStatement(node)) return;
            if (ts.isBlock(node)) {
                for (const stmt of node.statements) {
                    if (walk(stmt, bindings)) return true;
                }
                return;
            }
            if (ts.isIfStatement(node) || ts.isConditionalExpression(node)) {
                const condition = unwrap(ts.isIfStatement(node) ? node.expression : node.condition);
                walk(condition, bindings);
                if (![ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword].includes(condition.kind)) return;
                const branch = condition.kind === ts.SyntaxKind.TrueKeyword
                    ? node.thenStatement || node.whenTrue : node.elseStatement || node.whenFalse;
                return branch && walk(branch, bindings);
            }
            if (ts.isBinaryExpression(node) && [ts.SyntaxKind.AmpersandAmpersandToken,
                    ts.SyntaxKind.BarBarToken, ts.SyntaxKind.QuestionQuestionToken].includes(node.operatorToken.kind)) {
                walk(node.left, bindings);
                const left = unwrap(node.left);
                const active = node.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken && left.kind === ts.SyntaxKind.TrueKeyword
                    || node.operatorToken.kind === ts.SyntaxKind.BarBarToken && left.kind === ts.SyntaxKind.FalseKeyword
                    || node.operatorToken.kind === ts.SyntaxKind.QuestionQuestionToken && left.kind === ts.SyntaxKind.NullKeyword;
                if (active) walk(node.right, bindings);
                return;
            }
            if (ts.isWhileStatement(node) || ts.isForStatement(node) || ts.isForOfStatement(node)
                    || ts.isForInStatement(node) || ts.isSwitchStatement(node)) return;
            if (ts.isAwaitExpression(node) || ts.isReturnStatement(node)) settled(node.expression, bindings);
            ts.forEachChild(node, child => walk(child, bindings));
            return ts.isReturnStatement(node) || ts.isThrowStatement(node);
        }
        function inspect(node, bindings) {
            if (!node || frames >= 256) return;
            const key = [...bindings].map(([decl, type]) => decl.pos + ':' + type).sort().join('|');
            const seen = visited.get(node) || new Set();
            if (seen.has(key)) return;
            seen.add(key); visited.set(node, seen); frames++;
            if (!ts.isBlock(node)) settled(node, bindings);
            walk(node, bindings);
        }
        inspect(body, new Map());
        return issues.slice(0, 4);
    };
};
