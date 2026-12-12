// Source-only receiver evidence. Unknown objects never gain Locator methods.
module.exports = function sourceLocatorBindings(ts, file, {declaration, fixtureName, fixturePage}) {
    const changed = new Set();
    const methodReceivers = [];
    let methodWrite = false;
    const queries = new Set(['getByRole', 'getByLabel', 'getByText', 'getByPlaceholder',
        'getByAltText', 'getByTitle', 'getByTestId', 'locator', 'bySource', 'getBySource']);
    const refinements = new Set(['filter', 'first', 'last', 'nth', 'describe', 'or', 'and']);
    function writes(node) {
        if (ts.isIdentifier(node)) changed.add(declaration(node));
        else if (ts.isPropertyAccessExpression(node)) {
            if (queries.has(node.name.text) || refinements.has(node.name.text)) methodReceivers.push(node.expression);
        } else if (ts.isElementAccessExpression(node)) {
            if (!ts.isStringLiteralLike(node.argumentExpression) || queries.has(node.argumentExpression.text)
                    || refinements.has(node.argumentExpression.text)) methodReceivers.push(node.expression);
        }
        else ts.forEachChild(node, writes);
    }
    function mutations(node) {
        if (ts.isBinaryExpression(node) && node.operatorToken.kind >= ts.SyntaxKind.FirstAssignment
                && node.operatorToken.kind <= ts.SyntaxKind.LastAssignment) writes(node.left);
        if ((ts.isPrefixUnaryExpression(node) || ts.isPostfixUnaryExpression(node))
                && [ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(node.operator)) writes(node.operand);
        if ((ts.isForOfStatement(node) || ts.isForInStatement(node))
                && !ts.isVariableDeclarationList(node.initializer)) writes(node.initializer);
        ts.forEachChild(node, mutations);
    }
    mutations(file);
    function unwrap(node) {
        while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
                || ts.isNonNullExpression(node) || ts.isTypeAssertionExpression(node))) node = node.expression;
        return node;
    }
    function pageBinding(binding, seen, parameters) {
        if (fixturePage(binding)) return true;
        if (binding && ts.isBindingElement(binding) && !binding.initializer && !binding.dotDotDotToken
                && (binding.propertyName || binding.name).text === 'page'
                && ts.isObjectBindingPattern(binding.parent) && ts.isParameter(binding.parent.parent)) {
            const param = binding.parent.parent, cb = param.parent, call = cb.parent;
            if (cb.parameters[0] === param && ts.isCallExpression(call) && call.arguments.at(-1) === cb
                    && ts.isPropertyAccessExpression(call.expression)
                    && ['beforeEach', 'afterEach'].includes(call.expression.name.text)
                    && fixtureName(call.expression.expression) === 'test') return true;
        }
        if (binding && ts.isParameter(binding)) {
            const cb = binding.parent, call = cb.parent;
            if (cb.parameters[0] === binding && ts.isCallExpression(call) && call.arguments.length === 2
                    && call.arguments[1] === cb && !call.questionDotToken
                    && ['withFreshSession', 'withDirectVisit'].includes(fixtureName(call.expression))
                    && kind(call.arguments[0], new Set(seen), parameters) === 'page') return true;
        }
        return false;
    }
    function browserType(node, seen = new Set()) {
        if (!node || !ts.isTypeReferenceNode(node) || node.typeArguments?.length) return;
        const name = node.typeName;
        if (ts.isQualifiedName(name) && ts.isIdentifier(name.left) && name.left.text === 'ArcgenPlaywrightTypes'
                && !declaration(name.left) && ['Page', 'Locator'].includes(name.right.text)) return name.right.text.toLowerCase();
        const decl = declaration(name);
        if (!decl || seen.has(decl)) return;
        seen.add(decl);
        if (ts.isTypeAliasDeclaration(decl)) return browserType(decl.type, seen);
        if (ts.isImportSpecifier(decl) && ['playwright', 'playwright-core', '@playwright/test', 'playwright/test']
                .includes(decl.parent.parent.parent.moduleSpecifier.text)) {
            const type = (decl.propertyName || decl.name).text;
            if (['Page', 'Locator'].includes(type)) return type.toLowerCase();
        }
    }
    function kind(node, seen = new Set(), parameters = new Map()) {
        node = unwrap(node);
        if (!node) return 'unknown';
        if (ts.isIdentifier(node)) {
            const decl = declaration(node);
            if (!decl || seen.has(decl) || changed.has(decl)) return 'unknown';
            seen.add(decl);
            // Optional call-site evidence is local to a draft check, never a global
            // inference from all calls to a helper or its parameter's spelling.
            if (ts.isParameter(decl) && parameters.has(decl)) return parameters.get(decl);
            if (pageBinding(decl, seen, parameters)) return 'page';
            if (ts.isVariableDeclaration(decl) && decl.parent.flags & ts.NodeFlags.Const)
                return kind(decl.initializer, seen, parameters);
            if (ts.isParameter(decl)) return browserType(decl.type) || 'unknown';
            return 'unknown';
        }
        if (!ts.isCallExpression(node) || node.questionDotToken || !ts.isPropertyAccessExpression(node.expression)
                || node.expression.questionDotToken) return 'unknown';
        const receiver = kind(node.expression.expression, seen, parameters), name = node.expression.name.text;
        if (receiver === 'unknown' || methodWrite) return 'unknown';
        if (queries.has(name)) return 'locator';
        if (receiver === 'locator' && refinements.has(name)
                && (!['or', 'and'].includes(name) || node.arguments.length === 1
                    && kind(node.arguments[0], new Set(), parameters) === 'locator')) return 'locator';
        return 'unknown';
    }
    // A data object's `first`/`filter` field or indexed assignment is unrelated.
    // Be conservative only if a recognized browser object has its API replaced.
    methodWrite = methodReceivers.some(node => kind(node) !== 'unknown');
    const calls = {};
    function visit(node) {
        if (ts.isCallExpression(node) && !node.questionDotToken && ts.isPropertyAccessExpression(node.expression)
                && !node.expression.questionDotToken && ['getByRole', 'bySource', 'getBySource'].includes(node.expression.name.text)) {
            // TypeScript uses UTF-16 offsets; the Python source compiler uses Unicode code points.
            calls[Array.from(file.text.slice(0, node.end)).length] = methodWrite ? 'unknown' : kind(node.expression.expression);
        }
        ts.forEachChild(node, visit);
    }
    visit(file);
    // The in-process classifier is shared by draft checks; JSON evidence still
    // contains only the source hash and serialized call positions.
    return {sha256: require('node:crypto').createHash('sha256').update(file.text).digest('hex'), calls, kind};
};
