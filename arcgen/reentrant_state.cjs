// A nested synchronous call can replace a suspended reader's enclosing state.
// This is a bounded source advisory, not a proof of a wrong runtime outcome.
module.exports = function reentrantState(ts, source) {
    if (source.parseDiagnostics.length) return [];
    const options = {noLib: true, noResolve: true};
    const host = ts.createCompilerHost(options);
    host.getSourceFile = name => name === source.fileName ? source : undefined;
    const checker = ts.createProgram([source.fileName], options, host).getTypeChecker();
    const binding = node => ts.isIdentifier(node) ? checker.getSymbolAtLocation(node)?.declarations?.[0] : undefined;
    function owner(node) {
        return ts.findAncestor(node.parent, ts.isFunctionLike);
    }
    function within(node, parent) {
        return Boolean(ts.findAncestor(node, p => p === parent));
    }
    const functions = new Map();
    function collect(node) {
        if (ts.isFunctionDeclaration(node) && node.name && node.body && !node.asteriskToken
                && !node.modifiers?.some(m => m.kind === ts.SyntaxKind.AsyncKeyword))
            functions.set(node, {node, calls: [], resets: []});
        ts.forEachChild(node, collect);
    }
    collect(source);
    function scan(node, visit) {
        if (ts.isFunctionLike(node) || ts.isTypeNode(node)) return;
        visit(node);
        if (ts.isBlock(node)) {
            for (const statement of node.statements) {
                scan(statement, visit);
                if (ts.isReturnStatement(statement) || ts.isThrowStatement(statement)) break;
            }
            return;
        }
        if (ts.isIfStatement(node) && [ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword].includes(node.expression.kind)) {
            const branch = node.expression.kind === ts.SyntaxKind.TrueKeyword ? node.thenStatement : node.elseStatement;
            if (branch) scan(branch, visit);
            return;
        }
        ts.forEachChild(node, child => scan(child, visit));
    }
    function writes(node, variable) {
        return ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken
            && binding(node.left) === variable;
    }
    function finallyWrites(fn, variable) {
        let found = false;
        scan(fn.body, node => {
            if (ts.isTryStatement(node) && node.finallyBlock)
                scan(node.finallyBlock, value => { if (writes(value, variable)) found = true; });
        });
        return found;
    }
    for (const row of functions.values()) {
        scan(row.node.body, node => {
            if (ts.isCallExpression(node) && !node.questionDotToken) {
                const target = binding(node.expression);
                if (functions.has(target)) row.calls.push({node, target});
            }
            if (!ts.isExpressionStatement(node) || node.parent !== row.node.body
                    || !ts.isBinaryExpression(node.expression)) return;
            const assignment = node.expression, variable = binding(assignment.left);
            if (assignment.operatorToken.kind !== ts.SyntaxKind.EqualsToken
                    || !variable || !ts.isVariableDeclaration(variable) || !ts.isIdentifier(variable.name)
                    || !(variable.parent.flags & ts.NodeFlags.Let)) return;
            const outer = owner(variable);
            if (!outer || outer === row.node || !within(row.node, outer)) return;
            const value = assignment.right, parameter = binding(value);
            const resets = ts.isLiteralExpression(value) || value.kind === ts.SyntaxKind.TrueKeyword
                || value.kind === ts.SyntaxKind.FalseKeyword || value.kind === ts.SyntaxKind.NullKeyword
                || parameter && ts.isParameter(parameter) && parameter.parent === row.node;
            if (resets && !finallyWrites(row.node, variable)) row.resets.push({node, variable});
        });
    }
    function reaches(from, to, seen = new Set()) {
        if (from === to) return true;
        if (seen.has(from)) return false;
        seen.add(from);
        return functions.get(from)?.calls.some(call => reaches(call.target, to, seen)) || false;
    }
    function reads(node, variable) {
        let found = false;
        scan(node, child => {
            if (binding(child) !== variable) return;
            const parent = child.parent;
            if (!ts.isBinaryExpression(parent) || parent.left !== child
                    || parent.operatorToken.kind !== ts.SyntaxKind.EqualsToken) found = true;
        });
        return found;
    }
    function readAfter(call, variable) {
        let statement = call;
        while (statement.parent && !ts.isBlock(statement.parent)) {
            statement = statement.parent;
            if (ts.isFunctionLike(statement) || ts.isReturnStatement(statement) || ts.isThrowStatement(statement)) return false;
        }
        if (!statement.parent || ts.isReturnStatement(statement) || ts.isThrowStatement(statement)) return false;
        const siblings = statement.parent.statements;
        for (let i = siblings.indexOf(statement) + 1; i < siblings.length; i++) {
            if (reads(siblings[i], variable)) return true;
            let replaced = false;
            scan(siblings[i], node => { if (writes(node, variable)) replaced = true; });
            if (replaced) return false;
            if (ts.isReturnStatement(siblings[i]) || ts.isThrowStatement(siblings[i])) break;
        }
        return false;
    }
    const issues = [];
    for (const entry of functions.values()) {
        const affected = [];
        for (const reset of entry.resets) {
            let witness;
            for (const caller of functions.values()) {
                if (!reaches(entry.node, caller.node)) continue;
                const enteredAfterReset = caller === entry || entry.calls.some(call =>
                    call.node.getStart(source) > reset.node.end && reaches(call.target, caller.node));
                if (!enteredAfterReset) continue;
                witness = caller.calls.find(call => (caller !== entry || call.node.getStart(source) > reset.node.end)
                    && reaches(call.target, entry.node) && readAfter(call.node, reset.variable));
                if (witness) break;
            }
            if (witness) affected.push(reset.variable.name.text);
        }
        if (!affected.length) continue;
        issues.push({line: source.getLineAndCharacterOfPosition(entry.node.getStart(source)).line + 1,
            message: entry.node.name.text + ' resets enclosing state ' + [...new Set(affected)].join(', ')
                + ' while its direct call chain can reenter it, then read that same state after returning. '
                + 'Verify a nested call followed by more outer work. Each suspended call must retain the '
                + 'state it still needs; use call-local state or an explicit save/restore when appropriate.'});
        if (issues.length === 4) break;
    }
    return issues;
};
