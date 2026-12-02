// Bind a shared helper's sourceText argument at literal call sites. Keep the
// original module whenever a function or parameter has another possible use.
module.exports = function bindSourceText(ts, file, sources, {declaration}) {
    const ids = new Map();
    function collect(node) {
        if (ts.isIdentifier(node)) {
            if (!ids.has(node.text)) ids.set(node.text, []);
            ids.get(node.text).push(node);
        }
        ts.forEachChild(node, collect);
    }
    collect(file);
    const macros = ids.get('sourceText') || [];
    const edits = [];
    const binding = macros.map(declaration).find(Boolean);
    if (binding) {
        // sourceText is expanded at compile time. Writers sometimes import it alongside fixture helpers.
        if (!ts.isImportSpecifier(binding) || binding.propertyName || binding.isTypeOnly
                || binding.parent.parent.isTypeOnly
                || binding.parent.parent.parent.moduleSpecifier.text !== '../harness/acceptance_fixture.cjs'
                || macros.some(node => declaration(node) !== binding || node !== binding.name
                    && !(ts.isCallExpression(node.parent) && node.parent.expression === node))) return file.text;
        const list = binding.parent;
        const names = list.elements.filter(item => item !== binding).map(item => item.getText(file));
        edits.push([list.getStart(file), list.end, '{' + names.join(', ') + '}']);
    }
    for (const fn of file.statements) {
        if (!ts.isFunctionDeclaration(fn) || !fn.body || !fn.name || fn.typeParameters || fn.asteriskToken
                || fn.modifiers?.some(m => m.kind !== ts.SyntaxKind.AsyncKeyword)
                || fn.parameters.some(p => !ts.isIdentifier(p.name) || p.name.text === 'this'
                    || p.initializer || p.dotDotDotToken || p.questionToken)) continue;
        const inside = node => node.pos >= fn.body.pos && node.end <= fn.body.end;
        if (['arguments', 'eval'].some(name => ids.get(name)?.some(inside))) continue;
        const uses = ids.get(fn.name.text).filter(node => node !== fn.name);
        if (!uses.length || !uses.every(ref => declaration(ref) === fn && !inside(ref)
                && ts.isCallExpression(ref.parent) && ref.parent.expression === ref && !ref.parent.questionDotToken
                && !ref.parent.arguments.some(ts.isSpreadElement))) continue;
        fn.parameters.forEach((param, index) => {
            if (param.type && param.type.kind !== ts.SyntaxKind.StringKeyword) return;
            const reads = ids.get(param.name.text).filter(inside);
            if (!reads.length || !reads.every(ref => declaration(ref) === param && ts.isCallExpression(ref.parent)
                    && ref.parent.arguments.length === 1 && ref.parent.arguments[0] === ref
                    && macros.includes(ref.parent.expression) && !ref.parent.questionDotToken)) return;
            const args = uses.map(ref => ref.parent.arguments[index]);
            if (!args.every(arg => arg && ts.isStringLiteral(arg) && arg.getText(file).slice(1, -1) === arg.text
                    && /^[^'"\r\n\\]+$/.test(arg.text))) return;
            for (const arg of args) {
                // The ordinary macro compiler skips template literals, including interpolations.
                for (let parent = arg.parent; parent; parent = parent.parent)
                    if (ts.isTemplateExpression(parent)) return;
            }
            for (const ref of reads) edits.push([ref.parent.getStart(file), ref.parent.end, ref.getText(file)]);
            for (const arg of args) edits.push([arg.getStart(file), arg.end, 'sourceText(' + arg.getText(file) + ')']);
        });
    }
    let text = file.text;
    for (const [start, end, value] of edits.sort((a, b) => b[0] - a[0]))
        text = text.slice(0, start) + value + text.slice(end);
    return text;
};
