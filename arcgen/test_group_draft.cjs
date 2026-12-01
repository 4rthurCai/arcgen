// A serial group's first failure skips the remaining cases. Use the harness
// schedule for self-contained declarations. Preserve shared state and hooks.
module.exports = function independentGroups(ts, file, sources, {fixtureName}) {
    const edits = [];
    function selfContained(stmt) {
        if (ts.isImportDeclaration(stmt) || ts.isFunctionDeclaration(stmt) || ts.isEmptyStatement(stmt)) return true;
        if (!ts.isExpressionStatement(stmt) || !ts.isCallExpression(stmt.expression)) return false;
        const call = stmt.expression;
        const fn = call.expression;
        const args = call.arguments;
        if (fixtureName(fn) === 'test') {
            const cb = args.at(-1);
            return args.length >= 2 && ts.isStringLiteralLike(args[0]) &&
                (ts.isFunctionExpression(cb) || ts.isArrowFunction(cb));
        }
        if (!ts.isPropertyAccessExpression(fn) || fn.questionDotToken || call.questionDotToken) return false;
        const describe = fn.expression;
        if (!ts.isPropertyAccessExpression(describe) || describe.questionDotToken ||
                describe.name.text !== 'describe' || fixtureName(describe.expression) !== 'test') return false;
        if (fn.name.text === 'configure' && args.length === 1 && ts.isObjectLiteralExpression(args[0])) {
            const [mode] = args[0].properties;
            if (args[0].properties.length !== 1 || !ts.isPropertyAssignment(mode) ||
                    !(ts.isIdentifier(mode.name) || ts.isStringLiteral(mode.name)) || mode.name.text !== 'mode' ||
                    !ts.isStringLiteral(mode.initializer) || mode.initializer.text !== 'serial') return false;
            edits.push([mode.initializer.getStart(file), mode.initializer.end, "'default'"]);
            return true;
        }
        if (fn.name.text !== 'serial' || args.length !== 2 || !ts.isStringLiteralLike(args[0])) return false;
        const cb = args[1];
        if (!(ts.isFunctionExpression(cb) || ts.isArrowFunction(cb)) || !ts.isBlock(cb.body) ||
                !cb.body.statements.every(selfContained)) return false;
        edits.push([describe.end, fn.end, '']);
        return true;
    }
    if (!file.statements.every(selfContained)) return file.text;
    let text = file.text;
    for (const [start, end, replacement] of edits.sort((a, b) => b[0] - a[0])) {
        text = text.slice(0, start) + replacement + text.slice(end);
    }
    return text;
};
