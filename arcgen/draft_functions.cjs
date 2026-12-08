// Resolve local functions without executing a draft or trusting reassigned bindings.
module.exports = function draftFunctions(ts, file, {declaration}) {
    const changed = new Set();
    function unwrap(node) {
        while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)
                || ts.isNonNullExpression(node) || ts.isTypeAssertionExpression(node)
                || ts.isSatisfiesExpression(node))) node = node.expression;
        return node;
    }
    function write(node) {
        node = unwrap(node);
        if (!node) return;
        if (ts.isIdentifier(node)) changed.add(declaration(node));
        else if (ts.isPropertyAccessExpression(node) || ts.isElementAccessExpression(node)) return;
        else if (ts.isPropertyAssignment(node)) write(node.initializer);
        else if (ts.isShorthandPropertyAssignment(node)) write(node.name);
        else if (ts.isBinaryExpression(node)) write(node.left);
        else ts.forEachChild(node, write);
    }
    function mutations(node) {
        if (ts.isBinaryExpression(node) && node.operatorToken.kind >= ts.SyntaxKind.FirstAssignment
                && node.operatorToken.kind <= ts.SyntaxKind.LastAssignment) write(node.left);
        if ((ts.isPrefixUnaryExpression(node) || ts.isPostfixUnaryExpression(node))
                && [ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(node.operator)) write(node.operand);
        if (ts.isForOfStatement(node) || ts.isForInStatement(node)) write(node.initializer);
        ts.forEachChild(node, mutations);
    }
    mutations(file);
    return function callable(node, seen = new Set()) {
        node = unwrap(node);
        if (node && ts.isIdentifier(node)) {
            const decl = declaration(node);
            if (!decl || seen.has(decl) || changed.has(decl)) return;
            seen.add(decl);
            if (ts.isVariableDeclaration(decl)) {
                if (!(decl.parent.flags & (ts.NodeFlags.Const | ts.NodeFlags.Let))) return;
                return callable(decl.initializer, seen);
            }
            node = decl;
        }
        // Calling (or awaiting) a generator only creates its iterator.
        if (node && !node.asteriskToken
                && (ts.isFunctionDeclaration(node) || ts.isArrowFunction(node) || ts.isFunctionExpression(node))) return node;
    };
};
