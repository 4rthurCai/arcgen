// Repair only an extra title separator, never source identities or test contents.
module.exports = function testTitles(ts, file, sources, {fixtureName, declaration}) {
    const ids = new Set(sources.ids), assigned = new Set(sources.assigned);
    const inherited = new Set(sources.fixture_tests || []);
    const edits = [];
    function isTest(node) {
        return fixtureName(node) === 'test' || (ts.isIdentifier(node) &&
            inherited.has(node.text) && !declaration(node));
    }
    function titleEdit(title) {
        if (!title || !ts.isStringLiteralLike(title)) return;
        const token = /^(\S+)(?=\s)/.exec(title.text)?.[1];
        // A punctuation suffix can itself belong to a legal source ID.
        if (!token || ids.has(token)) return;
        const matches = [];
        for (let i = token.length - 1; i > 0 && /[:;,.]/.test(token[i]); i--) {
            const candidate = token.slice(0, i);
            if (ids.has(candidate)) matches.push(candidate);
        }
        if (matches.length !== 1 || !assigned.has(matches[0])) return;
        const start = title.getStart(file) + 1;
        const raw = file.text.slice(start, title.end - 1);
        // Leave escaped prefixes to ordinary validation; never align decoded
        // offsets with the source spelling or rewrite the rest of a literal.
        if (!raw.startsWith(token) || !/\s/.test(raw[token.length] || '')) return;
        edits.push([start + matches[0].length, start + token.length]);
    }
    function collect(statements) {
        for (const statement of statements) {
            const call = ts.isExpressionStatement(statement) && statement.expression;
            if (!call || !ts.isCallExpression(call) || call.questionDotToken
                    || call.arguments.some(ts.isSpreadElement)) continue;
            const fn = call.expression;
            if (isTest(fn) && call.arguments.length >= 2) {
                titleEdit(call.arguments[0]);
                continue; // Never descend into test bodies or their string data.
            }
            if (!ts.isPropertyAccessExpression(fn) || fn.questionDotToken
                    || fn.name.text !== 'describe' || !isTest(fn.expression)) continue;
            const body = call.arguments.at(-1);
            if (body && (ts.isArrowFunction(body) || ts.isFunctionExpression(body))
                    && ts.isBlock(body.body)) collect(body.body.statements);
        }
    }
    collect(file.statements);
    let text = file.text;
    for (const [start, end] of edits.reverse()) text = text.slice(0, start) + text.slice(end);
    return text;
};
