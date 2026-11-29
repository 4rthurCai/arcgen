// Correct record assertions only when their scope, roles and exact identity agree with the source.
module.exports = function normalize(ts, file, sources, {fixtureName, declaration}) {
    function constant(node) {
        const decl = node && declaration(node);
        return decl && ts.isVariableDeclaration(decl) && (decl.parent.flags & ts.NodeFlags.Const)
            ? decl.initializer : undefined;
    }
    function literal(node) {
        const value = node && (constant(node) || node);
        return value && ts.isStringLiteralLike(value) ? value.text : undefined;
    }
    function method(call, name) {
        return call && ts.isCallExpression(call) && ts.isPropertyAccessExpression(call.expression)
            && call.expression.name.text === name;
    }
    function awaited(statement) {
        return ts.isExpressionStatement(statement) && ts.isAwaitExpression(statement.expression)
            && statement.expression.expression;
    }
    function assertion(call, matcher) {
        if (!method(call, matcher)) return;
        const check = call.expression.expression;
        if (ts.isCallExpression(check) && fixtureName(check.expression) === 'expect' && check.arguments.length === 1)
            return check;
    }
    function exactName(options) {
        if (!options || !ts.isObjectLiteralExpression(options) || options.properties.length !== 2) return;
        const props = new Map(options.properties.filter(ts.isPropertyAssignment).map(p => [p.name.getText(file), p.initializer]));
        if (props.get('exact')?.kind === ts.SyntaxKind.TrueKeyword) return literal(props.get('name'));
    }
    function namesIdentity(given, name) {
        if (!name) return false;
        const escaped = name.replace(/[.*+?^{}$()|[\]\\]/g, '\\$&');
        return new RegExp('(?<![\\p{L}\\p{N}_])' + escaped + '(?![\\p{L}\\p{N}_])', 'u').test(given);
    }
    function members(locator, source, named) {
        if (method(locator, 'or') && locator.arguments.length === 1) {
            const left = members(locator.expression.expression, source, named);
            const right = members(locator.arguments[0], source, named);
            if (left && right && left.scope === right.scope && left.name === right.name)
                return {...left, roles: [...left.roles, ...right.roles].sort()};
            return;
        }
        if (!method(locator, 'getByRole') || locator.arguments.length !== (named ? 2 : 1)) return;
        const scope = constant(locator.expression.expression);
        const region = method(scope, 'describe') ? scope.expression.expression : scope;
        if (!method(region, 'getByRole') || !['region','list','table','group','grid','navigation'].includes(literal(region.arguments[0]))
                || exactName(region.arguments[1]) !== source.scope) return;
        const role = literal(locator.arguments[0]), name = named && exactName(locator.arguments[1]);
        if (!role || (named && !namesIdentity(source.given, name))) return;
        return {scope, name, roles: [role]};
    }
    const edits = [];
    function checkKeyboard(block, source) {
        if (block.statements.length < 2) return;
        const call = awaited(block.statements.at(-1)), previous = awaited(block.statements.at(-2));
        const check = assertion(call, 'toHaveAttribute'), visible = assertion(previous, 'toBeVisible');
        if (!check || !visible || previous.arguments.length || call.arguments.length !== 1
                || literal(call.arguments[0])?.toLowerCase() !== 'tabindex') return;
        const target = check.arguments[0];
        if (!ts.isIdentifier(target) || declaration(target) !== declaration(visible.arguments[0])) return;
        const entry = members(constant(target), source, true);
        if (!entry || !entry.roles.every(role => role === 'button' || role === 'link')) return;
        edits.push([call.expression.name.getStart(file), call.end, 'toBeTabReachable()']);
    }
    function checkLimit(block, source) {
        for (let i = 1; i < block.statements.length; i++) {
            const count = awaited(block.statements[i - 1]), visible = awaited(block.statements[i]);
            const broad = assertion(count, 'toHaveCount'), specific = assertion(visible, 'toBeVisible');
            if (!broad || count.arguments.length !== 1 || count.arguments[0].getText(file) !== '1'
                    || !specific || visible.arguments.length) continue;
            const target = broad.arguments[0];
            const all = members(constant(target), source, false);
            const one = members(specific.arguments[0], source, true);
            if (!all || !one || all.scope !== one.scope || all.roles.join(',') !== one.roles.join(',')) continue;
            // Wait for the actual member first. A temporarily empty list is always under its limit.
            const limit = broad.expression.getText(file) + '.poll(() => ' + target.getText(file) +
                '.count()).toBeLessThanOrEqual(' + source.limit + ')';
            edits.push([count.getStart(file), count.end, visible.getText(file)], [visible.getStart(file), visible.end, limit]);
        }
    }
    for (const statement of file.statements) {
        const test = ts.isExpressionStatement(statement) && statement.expression;
        if (!test || !ts.isCallExpression(test) || fixtureName(test.expression) !== 'test') continue;
        const id = literal(test.arguments[0])?.split(/\s/, 1)[0];
        const counts = sources.counts[id], tab = sources.tab[id];
        const run = test.arguments[1];
        const named = sources.named?.[id];
        if (!run || !ts.isArrowFunction(run) || !ts.isBlock(run.body)) continue;
        if (named) require('./named_count_draft.cjs')(ts, file, run, named,
            {constant, declaration, exactName, fixtureName, literal, method}, edits);
        if (!counts && !tab) continue;
        for (const statement of run.body.statements) {
            const call = awaited(statement);
            if (!method(call, 'step') || fixtureName(call.expression.expression) !== 'test') continue;
            const title = literal(call.arguments[0])?.match(/^(\S+)\s+Then\b/i);
            const callback = call.arguments[1];
            if (!title || !callback || !ts.isArrowFunction(callback) || !ts.isBlock(callback.body)) continue;
            if (counts?.[title[1]]) checkLimit(callback.body, counts[title[1]]);
            if (tab?.[title[1]] && statement === run.body.statements.at(-1)) checkKeyboard(callback.body, tab[title[1]]);
        }
    }
    let text = file.text;
    for (const [start, end, replacement] of edits.sort((a, b) => b[0] - a[0])) text = text.slice(0, start) + replacement + text.slice(end);
    return text;
};
