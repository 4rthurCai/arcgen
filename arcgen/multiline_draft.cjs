// Restore a single field assertion only when the source, fill and complete sequence of
// literal line checks agree. All edits use offsets in the original TypeScript string.
module.exports = function normalize(ts, file, sources, {fixtureName, declaration}) {
    const edits = [];
    function method(call, name) {
        return call && ts.isCallExpression(call) && ts.isPropertyAccessExpression(call.expression)
            && call.expression.name.text === name;
    }
    function awaited(statement) {
        return ts.isExpressionStatement(statement) && ts.isAwaitExpression(statement.expression)
            && statement.expression.expression;
    }
    function exactLine(call) {
        if (!method(call, 'toBeVisible') || call.arguments.length) return;
        const check = call.expression.expression;
        if (!ts.isCallExpression(check) || fixtureName(check.expression) !== 'expect' || check.arguments.length !== 1) return;
        const target = check.arguments[0];
        if (!method(target, 'getByText') || !ts.isIdentifier(target.expression.expression)
                || target.expression.expression.text === 'page') return;
        const [line, options] = target.arguments;
        if (!line || !ts.isStringLiteralLike(line) || !options || !ts.isObjectLiteralExpression(options)
                || options.properties.length !== 1) return;
        const exact = options.properties[0];
        if (ts.isPropertyAssignment(exact) && exact.name.getText(file) === 'exact'
                && exact.initializer.kind === ts.SyntaxKind.TrueKeyword)
            return {scope: target.expression.expression.text, line};
    }
    function filledLines(arg, source) {
        if (!arg) return;
        const decl = declaration(arg);
        if (decl && ts.isVariableDeclaration(decl) && (decl.parent.flags & ts.NodeFlags.Const)) arg = decl.initializer;
        if (!arg || !ts.isStringLiteralLike(arg)) return;
        const lines = arg.text.split('\n');
        if (lines.length < 2 || !lines.every(s => s.trim() === s && s.length)) return;
        const separators = ['\n', '\\n', ' followed by a newline and ', ' followed by a line break and '];
        if (separators.some(separator => source.includes(lines.join(separator)))) return lines;
    }
    function field(call) {
        if (method(call, 'describe')) call = call.expression.expression;
        if (method(call, 'getByLabel') || method(call, 'getByPlaceholder')) return true;
        const role = method(call, 'getByRole') && call.arguments[0];
        return role && ts.isStringLiteralLike(role) && ['textbox', 'searchbox', 'combobox'].includes(role.text);
    }
    function block(body, source, values) {
        if (!body || !ts.isBlock(body)) return;
        for (let i = 0; i < body.statements.length; i++) {
            const statement = body.statements[i];
            const call = awaited(statement);
            if (method(call, 'fill') && call.arguments.length === 1 && field(call.expression.expression)) {
                const lines = filledLines(call.arguments[0], source);
                if (lines) values.set(lines.join('\n'), lines);
            } else if (method(call, 'step') && fixtureName(call.expression.expression) === 'test') {
                const callback = call.arguments[1];
                if (callback && ts.isArrowFunction(callback)) block(callback.body, source, values);
            } else {
                const first = exactLine(call);
                if (!first || values.size !== 1) continue;
                const [value, lines] = values.entries().next().value;
                if (lines[0] !== first.line.text || i + lines.length > body.statements.length) continue;
                if (!lines.slice(1).every((line, k) => {
                    const next = exactLine(awaited(body.statements[i + k + 1]));
                    return next?.scope === first.scope && next.line.text === line;
                })) continue;
                const end = body.statements[i + lines.length - 1].end;
                const replacement = file.text.slice(statement.getStart(file), first.line.getStart(file))
                    + JSON.stringify(value) + file.text.slice(first.line.end, statement.end);
                edits.push([statement.getStart(file), end, replacement]);
                i += lines.length - 1;
            }
        }
    }
    for (const statement of file.statements) {
        const call = ts.isExpressionStatement(statement) && statement.expression;
        if (!call || !ts.isCallExpression(call) || fixtureName(call.expression) !== 'test') continue;
        const [title, run] = call.arguments;
        if (!title || !ts.isStringLiteralLike(title) || !run || !ts.isArrowFunction(run)) continue;
        const source = sources[title.text.split(/\s/, 1)[0]];
        if (source) block(run.body, source, new Map());
    }
    let text = file.text;
    for (const [start, end, replacement] of edits.reverse()) text = text.slice(0, start) + replacement + text.slice(end);
    return text;
};
