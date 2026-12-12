// Narrow author diagnostic. An assertion about the first tab cannot verify
// the destination opened by withDirectVisit. Do not infer anything about
// arbitrary helpers or callbacks with other operations.
module.exports = function originalVisitAssertion(ts, {declaration, fixturePage, fixtureName}) {
    function plainCall(node) {
        return node && ts.isCallExpression(node) && !node.questionDotToken
            && !node.arguments.some(ts.isSpreadElement);
    }
    return function check(call) {
        const [page, callback] = call.arguments;
        const source = fixturePage(declaration(page));
        if (!source || !(ts.isArrowFunction(callback) || ts.isFunctionExpression(callback))
                || callback.asteriskToken || callback.parameters.length > 1) return false;
        const param = callback.parameters[0];
        if (param && (!ts.isIdentifier(param.name) || param.initializer || param.dotDotDotToken)) return false;
        let expr = callback.body;
        if (ts.isBlock(expr)) {
            if (expr.statements.length !== 1) return false;
            const stmt = expr.statements[0];
            if (ts.isReturnStatement(stmt)) expr = stmt.expression;
            else if (ts.isExpressionStatement(stmt) && ts.isAwaitExpression(stmt.expression)) expr = stmt.expression;
            else return false;
        }
        if (expr && ts.isAwaitExpression(expr)) expr = expr.expression;
        if (!plainCall(expr) || !ts.isPropertyAccessExpression(expr.expression)) return false;
        const matcher = expr.expression;
        const expect = matcher.expression;
        if (matcher.questionDotToken || !plainCall(expect) || fixtureName(expect.expression) !== 'expect'
                || !expect.arguments.length) return false;
        const observed = expect.arguments[0];
        if (['toHaveTitle', 'toHaveURL'].includes(matcher.name.text)) {
            if (declaration(observed) !== source) return false;
        } else {
            if (!['toBeVisible', 'toHaveText', 'toContainText', 'toHaveAccessibleName'].includes(matcher.name.text)
                    || !plainCall(observed) || !ts.isPropertyAccessExpression(observed.expression)
                    || observed.expression.questionDotToken
                    || !/^(getBy(Role|Text|Label|TestId|Placeholder|AltText|Title)|locator)$/.test(observed.expression.name.text)
                    || declaration(observed.expression.expression) !== source) return false;
        }
        // A callback reading both pages can intentionally compare them.
        function usesVisit(node) {
            return ts.isIdentifier(node) && (node.text === 'arguments' || (param && declaration(node) === param))
                || ts.forEachChild(node, usesVisit);
        }
        return !usesVisit(expr);
    };
};
