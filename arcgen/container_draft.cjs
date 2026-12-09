// Bind a mistaken fixture root without treating displayed code as JavaScript.
module.exports = function containerRoot(ts, file, sources, {fixtureName, declaration}) {
    const imported = new Map(), edits = [], callbacks = [];
    const inherited = new Set(sources.fixture_tests || []);
    const identifiers = new Set(), exported = new Set();
    const refContexts = new Map();
    function reference(node) {
        if (!ts.isIdentifier(node)) return false;
        const parent = node.parent;
        if (ts.isShorthandPropertyAssignment(parent)) return true;
        if (ts.isBindingElement(parent) && parent.propertyName === node) return false;
        if (parent.name === node || ts.isImportSpecifier(parent) || ts.isExportSpecifier(parent)
                || ts.isBreakStatement(parent) || ts.isContinueStatement(parent) || ts.isLabeledStatement(parent)) return false;
        return true;
    }
    function written(node) {
        while (node.parent && (ts.isParenthesizedExpression(node.parent)
                || ts.isAsExpression(node.parent) || ts.isNonNullExpression(node.parent)
                || ts.isTypeAssertionExpression(node.parent) || ts.isSatisfiesExpression(node.parent)
                || ts.isShorthandPropertyAssignment(node.parent)
                || ts.isSpreadElement(node.parent) || ts.isSpreadAssignment(node.parent)
                || ts.isPropertyAssignment(node.parent) && node.parent.initializer === node
                || ts.isArrayLiteralExpression(node.parent) || ts.isObjectLiteralExpression(node.parent))) node = node.parent;
        const p = node.parent;
        return (ts.isBinaryExpression(p) && p.left === node &&
            p.operatorToken.kind >= ts.SyntaxKind.FirstAssignment && p.operatorToken.kind <= ts.SyntaxKind.LastAssignment)
            || ((ts.isPrefixUnaryExpression(p) || ts.isPostfixUnaryExpression(p)) &&
                [ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(p.operator))
            || ((ts.isForOfStatement(p) || ts.isForInStatement(p)) && p.initializer === node);
    }
    function walk(node, visit, types = false) {
        if (!types && ts.isTypeNode(node)) return;
        visit(node);
        ts.forEachChild(node, child => walk(child, visit, types));
    }
    walk(file, node => { if (ts.isIdentifier(node)) identifiers.add(node.text); });
    function freshPage() {
        let name = '__arcPage', suffix = 1;
        while (identifiers.has(name)) name = '__arcPage' + ++suffix;
        identifiers.add(name);
        return name;
    }
    for (const stmt of file.statements) {
        if (ts.isExportDeclaration(stmt) && !stmt.moduleSpecifier && stmt.exportClause && ts.isNamedExports(stmt.exportClause))
            for (const item of stmt.exportClause.elements) exported.add((item.propertyName || item.name).text);
        if (!ts.isImportDeclaration(stmt) || stmt.moduleSpecifier.text !== '../harness/acceptance_fixture.cjs'
                || stmt.importClause?.isTypeOnly) continue;
        const bindings = stmt.importClause?.namedBindings;
        if (!bindings || !ts.isNamedImports(bindings)) continue;
        for (const item of bindings.elements) {
            if (!item.isTypeOnly && (item.propertyName || item.name).text === 'container')
                imported.set(item, {item, bindings, references: []});
        }
    }
    function isTest(fn) {
        return fixtureName(fn) === 'test' || (ts.isIdentifier(fn) && inherited.has(fn.text) && !declaration(fn));
    }
    function collect(statements) {
        for (const stmt of statements) {
            const call = ts.isExpressionStatement(stmt) && stmt.expression;
            if (!call || !ts.isCallExpression(call) || call.questionDotToken || call.arguments.some(ts.isSpreadElement)) continue;
            const fn = call.expression, cb = call.arguments.at(-1);
            if (!cb || !(ts.isArrowFunction(cb) || ts.isFunctionExpression(cb)) || cb.asteriskToken || !ts.isBlock(cb.body)) continue;
            if (ts.isPropertyAccessExpression(fn) && !fn.questionDotToken && fn.name.text === 'describe' && isTest(fn.expression)) {
                collect(cb.body.statements);
                continue;
            }
            if (!isTest(fn) || call.arguments.length < 2 || call.arguments.some(ts.isSpreadElement)) continue;
            const param = cb.parameters[0];
            if (!param || param.initializer || param.dotDotDotToken || !ts.isObjectBindingPattern(param.name)) continue;
            const fields = param.name.elements;
            if (fields.some(e => e.initializer || e.dotDotDotToken || !ts.isIdentifier(e.name)
                    || e.propertyName && !ts.isIdentifier(e.propertyName))) continue;
            if (new Set(fields.map(e => e.name.text)).size !== fields.length) continue;
            const context = {cb, param, fields, local: new Set(), blocked: new Set(), imports: new Set()};
            function uses(node, eligible = true) {
                if (ts.isTypeNode(node)) return;
                if (ts.isFunctionLike(node)) {
                    const step = node.parent, access = step && ts.isCallExpression(step) && step.expression;
                    eligible = eligible && !node.asteriskToken && access && ts.isPropertyAccessExpression(access)
                        && !access.questionDotToken && access.name.text === 'step' && isTest(access.expression)
                        && !step.questionDotToken && step.arguments.at(-1) === node && !step.arguments.some(ts.isSpreadElement);
                }
                if (reference(node)) {
                    const decl = declaration(node);
                    if (imported.has(decl)) {
                        if (eligible && !written(node)) { refContexts.set(node, context); context.imports.add(decl); }
                    } else if (node.text === 'container' && !decl) {
                        (!eligible || written(node) ? context.blocked : context.local).add(node.text);
                    }
                }
                ts.forEachChild(node, child => uses(child, eligible));
            }
            uses(cb.body);
            callbacks.push(context);
        }
    }
    collect(file.statements);
    walk(file, node => {
        if (reference(node)) {
            const entry = imported.get(declaration(node));
            if (entry) entry.references.push(node);
        }
    }, true); // Type-query uses block import removal but never trigger a page binding.
    const removed = new Set();
    for (const [decl, entry] of imported) {
        if (exported.has(entry.item.name.text) || !entry.references.every(ref => refContexts.has(ref))) continue;
        removed.add(decl);
        const tokens = entry.bindings.getChildren(file).find(ts.isSyntaxList).getChildren(file);
        const index = tokens.indexOf(entry.item);
        const comma = tokens[index + 1]?.kind === ts.SyntaxKind.CommaToken ? tokens[index + 1]
            : tokens[index - 1]?.kind === ts.SyntaxKind.CommaToken ? tokens[index - 1] : null;
        edits.push([entry.item.getStart(file), entry.item.end, '']);
        if (comma) edits.push([comma.getStart(file), comma.end, '']);
    }
    for (const context of callbacks) {
        const {cb, param, fields} = context;
        let page = fields.find(e => (e.propertyName || e.name).text === 'page')?.name.text;
        for (const element of fields) {
            if ((element.propertyName || element.name).text !== 'container') continue;
            if (element.propertyName) edits.push([element.propertyName.getStart(file), element.propertyName.end, 'page']);
            else edits.push([element.name.getStart(file), element.name.getStart(file), 'page: ']);
            page ||= element.name.text;
        }
        const roots = new Set([...context.local].filter(name => !context.blocked.has(name)));
        for (const decl of context.imports) if (removed.has(decl)) roots.add(decl.name.text);
        if (!roots.size) continue;
        if (!page) {
            page = freshPage();
            const start = param.name.getStart(file) + 1;
            edits.push([start, start, 'page: ' + page + (fields.length ? ', ' : '')]);
        }
        edits.push([cb.body.getStart(file) + 1, cb.body.getStart(file) + 1,
            ' ' + [...roots].map(name => 'const ' + name + ' = ' + page + ';').join(' ')]);
    }
    let text = file.text;
    const unique = [...new Map(edits.map(edit => [JSON.stringify(edit), edit])).values()];
    for (const [start, end, replacement] of unique.sort((a, b) => b[0] - a[0]))
        text = text.slice(0, start) + replacement + text.slice(end);
    return text;
};
