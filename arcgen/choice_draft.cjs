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
    function selectTag(node) {
        node = resolved(node);
        return node && ts.isCallExpression(node) && !node.questionDotToken && node.arguments.length === 1
            && ts.isPropertyAccessExpression(node.expression) && !node.expression.questionDotToken
            && node.expression.name.text === 'locator' && ts.isStringLiteralLike(node.arguments[0])
            && node.arguments[0].text === 'select' && locator(node.expression.expression);
    }
    function nativeCount(node) {
        node = unwrap(node); // A saved count may predate a render or navigation.
        if (!node || !ts.isAwaitExpression(node)) return;
        const call = unwrap(node.expression);
        if (!ts.isCallExpression(call) || call.questionDotToken || call.arguments.length
                || !ts.isPropertyAccessExpression(call.expression) || call.expression.questionDotToken
                || call.expression.name.text !== 'count') return;
        const target = resolved(call.expression.expression);
        if (!target || !ts.isCallExpression(target) || target.questionDotToken || target.arguments.length !== 1
                || !ts.isPropertyAccessExpression(target.expression) || target.expression.questionDotToken
                || target.expression.name.text !== 'and') return;
        const left = target.expression.expression, right = target.arguments[0];
        if (combobox(left) && selectTag(right)) return JSON.stringify(identity(left));
        if (selectTag(left) && combobox(right)) return JSON.stringify(identity(right));
    }
    function nativeCondition(node) {
        node = unwrap(node);
        if (!node) return;
        if (ts.isPrefixUnaryExpression(node) && node.operator === ts.SyntaxKind.ExclamationToken) {
            const proof = nativeCondition(node.operand);
            return proof && {...proof, branch: !proof.branch};
        }
        const field = nativeCount(node);
        if (field) return {field, branch: true};
        if (!ts.isBinaryExpression(node) || !ts.isNumericLiteral(unwrap(node.right))) return;
        const counted = nativeCount(node.left), value = Number(unwrap(node.right).text);
        if (!counted) return;
        const op = node.operatorToken.kind;
        if (value === 0 && [ts.SyntaxKind.GreaterThanToken, ts.SyntaxKind.ExclamationEqualsToken,
                ts.SyntaxKind.ExclamationEqualsEqualsToken].includes(op)) return {field: counted, branch: true};
        if ([0, 1].includes(value) && [ts.SyntaxKind.EqualsEqualsToken,
                ts.SyntaxKind.EqualsEqualsEqualsToken].includes(op)) return {field: counted, branch: value === 1};
    }
    function oppositeSelection(branch, field, label) {
        if (!branch) return false;
        let opened = false;
        const statements = ts.isBlock(branch) ? branch.statements : [branch];
        for (const statement of statements) {
            // Allow ordinary locator/id bindings, but no conditional, catch or
            // detached helper to stand in for an awaited alternative action.
            if (ts.isVariableStatement(statement)) continue;
            if (!ts.isExpressionStatement(statement) || !ts.isAwaitExpression(statement.expression)) return false;
            const call = unwrap(statement.expression.expression);
            if (!ts.isCallExpression(call) || call.questionDotToken) return false;
            if (fixtureName(call.expression) === 'chooseOptionByLabel' && call.arguments.length === 2
                    && JSON.stringify(identity(call.arguments[0])) === field
                    && JSON.stringify(identity(call.arguments[1])) === label) return true;
            const fn = call.expression;
            if (!ts.isPropertyAccessExpression(fn) || fn.questionDotToken || fn.name.text !== 'click'
                    || call.arguments.length) return false; // trial clicks do not perform the action.
            const target = resolved(fn.expression);
            if (JSON.stringify(identity(target)) === field) { opened = true; continue; }
            if (!opened || !target || !ts.isCallExpression(target) || target.arguments.length !== 2
                    || !ts.isPropertyAccessExpression(target.expression) || target.expression.name.text !== 'getByRole'
                    || !locator(target.expression.expression)) return false;
            const [role, opts] = target.arguments;
            if (!ts.isStringLiteralLike(role) || role.text !== 'option' || !ts.isObjectLiteralExpression(opts)
                    || opts.properties.length !== 2 || !opts.properties.every(p =>
                        (ts.isPropertyAssignment(p) || ts.isShorthandPropertyAssignment(p))
                        && (ts.isIdentifier(p.name) || ts.isStringLiteralLike(p.name)))) return false;
            const fields = new Map(opts.properties.map(p => [p.name.text,
                ts.isShorthandPropertyAssignment(p) ? p.name : p.initializer]));
            return fields.get('exact')?.kind === ts.SyntaxKind.TrueKeyword
                && JSON.stringify(identity(fields.get('name'))) === label;
        }
        return false;
    }
    function guardedNative(node, field, label) {
        for (let parent = node.parent; parent && !ts.isFunctionLike(parent); parent = parent.parent)
            if (ts.isTryStatement(parent) && parent.catchClause) return false;
        let child = node;
        // A guard on a helper's caller does not prove the helper's own path.
        for (let parent = node.parent; parent && !ts.isFunctionLike(parent); child = parent, parent = parent.parent) {
            if (!ts.isIfStatement(parent)) continue;
            const proof = nativeCondition(parent.expression);
            const branch = proof && (proof.branch ? parent.thenStatement : parent.elseStatement);
            if (proof?.field === field && child === branch
                    && (branch === node || ts.isBlock(branch) && branch.statements[0] === node))
                return oppositeSelection(proof.branch ? parent.elseStatement : parent.thenStatement, field, label);
            return false; // An intervening unknown branch can skip the selection.
        }
        return false;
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
        if (!((ts.isPropertyAssignment(field) || ts.isShorthandPropertyAssignment(field))
            && (ts.isIdentifier(field.name) || ts.isStringLiteralLike(field.name)) && field.name.text === 'label'
            && combobox(call.expression.expression))) return;
        const key = JSON.stringify(identity(call.expression.expression));
        const value = ts.isShorthandPropertyAssignment(field) ? field.name : field.initializer;
        return guardedNative(node, key, JSON.stringify(identity(value))) ? undefined : key;
    }
    return {labelOnlySelection, nativeEvidence};
};
