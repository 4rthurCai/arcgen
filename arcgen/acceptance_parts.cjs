// Split a draft at actual top-level test declarations, without executing the module.
const fs = require('node:fs');
const ts = require(require.resolve('typescript', {paths: [process.cwd()]}));
const input = fs.readFileSync(0, 'utf8');
const normalizers = {'--record': './record_draft.cjs',
    '--source-text': './source_text_draft.cjs', '--independent-groups': './test_group_draft.cjs',
    '--test-titles': './test_title_draft.cjs', '--container-root': './container_draft.cjs'};
const normalizer = normalizers[process.argv[2]];
const browserTypes = process.argv[2] === '--browser-types';
const fixtureRoles = process.argv[2] === '--fixture-roles';
const fixtureImport = process.argv[2] === '--fixture-test-import';
const splitDraft = process.argv[2] === '--split';
const draft = normalizer || browserTypes || fixtureRoles || fixtureImport || splitDraft ? JSON.parse(input) : null;
const text = draft ? draft.text : input;
const file = ts.createSourceFile('draft.ts', text, ts.ScriptTarget.Latest, true);
const tests = [];
const names = new Set();
const imports = [];
let importsOnly = true;
const fixtureChecks = new Set(['expectExactText', 'expectTextToken', 'expectRecordSet', 'expectNamedRecordSet', 'expectSelectedLabel', 'expectCopiedText']);
if (file.parseDiagnostics.length) {
    if (process.argv[2] === '--author-policy') {
        process.stdout.write(ts.flattenDiagnosticMessageText(file.parseDiagnostics[0].messageText, '\n'));
        process.exit(2);
    }
    if (process.argv[2] !== '--source-locators') process.exit(1);
    // Let the existing draft/TypeScript validation report the syntax failure.
    process.stdout.write('null');
    return;
}
if (process.argv[2] === '--verify-source-text') {
    function visit(node) {
        if (ts.isCallExpression(node) && ts.isIdentifier(node.expression)
                && node.expression.text === 'sourceText') process.exit(1);
        ts.forEachChild(node, visit);
    }
    visit(file);
    return;
}
if (process.argv[2] === '--module-paths') {
    const paths = [];
    function visit(node) {
        if ((ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) && node.moduleSpecifier)
            paths.push(node.moduleSpecifier.text);
        else if (ts.isExternalModuleReference(node)) paths.push(node.expression.text);
        else if (ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.ImportKeyword)
            paths.push('<dynamic import>');
        ts.forEachChild(node, visit);
    }
    visit(file);
    process.stdout.write(JSON.stringify(paths));
    return;
}
// Bind this source only. Local fixture aliases and helpers can be resolved without loading
// an app or executing any code. A shadowed expect and an uncalled helper supply no evidence.
const options = {noLib: true, noResolve: true};
const host = ts.createCompilerHost(options);
host.getSourceFile = name => name === file.fileName ? file : undefined;
const checker = ts.createProgram([file.fileName], options, host).getTypeChecker();
function declaration(node) {
    if (!node || !ts.isIdentifier(node)) return;
    const symbol = ts.isShorthandPropertyAssignment(node.parent) && node.parent.name === node
        ? checker.getShorthandAssignmentValueSymbol(node.parent) : checker.getSymbolAtLocation(node);
    return symbol?.declarations?.[0];
}
const callable = require('./draft_functions.cjs')(ts, file, {declaration});
if (fixtureImport) {
    let result = text;
    for (const stmt of file.statements) {
        if (!ts.isImportDeclaration(stmt) || stmt.moduleSpecifier.text !== '../harness/acceptance_fixture.cjs') continue;
        const clause = stmt.importClause;
        if (clause?.name?.text !== 'test' || clause.isTypeOnly || stmt.attributes) continue;
        const names = clause.namedBindings;
        if (names && (!ts.isNamedImports(names) || names.elements.some(item => item.name.text === 'test'))) continue;
        let registers = false, ambiguous = false;
        function inspectUse(node) {
            if (node !== clause.name && declaration(node) === clause) {
                const parent = node.parent;
                if (ts.isCallExpression(parent) && parent.expression === node) {
                    const callback = parent.arguments.at(-1);
                    if (parent.arguments.length >= 2 && ts.isStringLiteralLike(parent.arguments[0]) &&
                            (ts.isArrowFunction(callback) || ts.isFunctionExpression(callback))) registers = true;
                } else if (ts.isTypeQueryNode(parent) && parent.exprName === node) {
                    // Erased `typeof test` types do not use the default value at runtime.
                } else if (!(ts.isPropertyAccessExpression(parent) && parent.expression === node &&
                        /^(step|describe|beforeEach|afterEach|beforeAll|afterAll|use)$/.test(parent.name.text))) {
                    ambiguous = true;
                }
            }
            ts.forEachChild(node, inspectUse);
        }
        inspectUse(file);
        if (!registers || ambiguous) continue;
        if (names) {
            // Move the opening brace before the default name, retaining the comma and trivia.
            const brace = names.getStart(file);
            result = text.slice(0, brace) + text.slice(brace + 1);
        }
        const start = clause.name.getStart(file);
        result = result.slice(0, start) + (names ? '{ test' : '{ test }') + result.slice(clause.name.end);
        break;
    }
    process.stdout.write(JSON.stringify(result));
    return;
}
function fixtureName(node) {
    const decl = declaration(node);
    if (decl && ts.isImportSpecifier(decl) && !decl.isTypeOnly && !decl.parent.parent.isTypeOnly
            && decl.parent.parent.parent.moduleSpecifier.text === '../harness/acceptance_fixture.cjs')
        return (decl.propertyName ?? decl.name).text;
}
function fixturePage(binding) {
    if (!binding || !ts.isBindingElement(binding) || binding.dotDotDotToken || binding.initializer
            || (binding.propertyName || binding.name).text !== 'page'
            || !ts.isObjectBindingPattern(binding.parent)) return false;
    const param = binding.parent.parent;
    if (!ts.isParameter(param)) return false;
    const cb = param.parent, call = cb.parent;
    if (cb.parameters[0] === param && ts.isCallExpression(call) && call.arguments.length >= 2
            && call.arguments.at(-1) === cb && fixtureName(call.expression) === 'test') return binding;
}
if (process.argv[2] === '--source-locators') {
    process.stdout.write(JSON.stringify(require('./source_locator_bindings.cjs')(
        ts, file, {declaration, fixtureName, fixturePage})));
    return;
}
if (process.argv[2] === '--author-policy') {
    process.stdout.write(JSON.stringify(require('./acceptance_policy.cjs')(ts, file, {declaration, fixtureName, fixtureChecks})));
    return;
}
if (browserTypes) {
    const browserHandles = new Set(['Page', 'Locator', 'BrowserContext']);
    function supportedType(module, name) {
        if (module === 'playwright' || module === 'playwright-core') return browserHandles.has(name);
        return (module === '@playwright/test' || module === 'playwright/test')
            && (browserHandles.has(name) || name === 'TestInfo');
    }
    const edits = [];
    function hasFixturePage(node) {
        if (ts.isBindingElement(node) && ts.isIdentifier(node.name)
                && node.name.text === 'page' && fixturePage(node)) return true;
        return ts.forEachChild(node, hasFixturePage);
    }
    const canBindPageType = /\btypeof\s+page\s*\./.test(text) && hasFixturePage(file);
    function collect(node) {
        if (ts.isImportDeclaration(node) && node.importClause?.isTypeOnly && !node.importClause.name && !node.attributes) {
            const names = node.importClause.namedBindings;
            if (names && ts.isNamedImports(names) && names.elements.length
                    && names.elements.every(item => supportedType(node.moduleSpecifier.text, (item.propertyName || item.name).text))) {
                const aliases = names.elements.map(item => 'type ' + item.name.text + ' = ArcgenPlaywrightTypes.'
                    + (item.propertyName || item.name).text + ';');
                edits.push([node.getStart(file), node.end, aliases.join('\n')]);
            }
            return;
        }
        if (ts.isImportTypeNode(node) && !node.isTypeOf && !node.attributes && !node.typeArguments
                && ts.isLiteralTypeNode(node.argument) && ts.isStringLiteral(node.argument.literal)
                && node.qualifier && ts.isIdentifier(node.qualifier)
                && supportedType(node.argument.literal.text, node.qualifier.text))
            edits.push([node.getStart(file), node.end, 'ArcgenPlaywrightTypes.' + node.qualifier.text]);
        // Helpers may live outside the callback that owns the browser page.
        // Repair only erased member type queries. A real value must still resolve.
        if (canBindPageType && ts.isTypeQueryNode(node) && !node.typeArguments?.length
                && ts.isQualifiedName(node.exprName) && ts.isIdentifier(node.exprName.left)
                && node.exprName.left.text === 'page' && !declaration(node.exprName.left)) {
            edits.push([node.getStart(file), node.end, "ArcgenPlaywrightTypes.Page['" + node.exprName.right.text + "']"]);
        }
        ts.forEachChild(node, collect);
    }
    // A local declaration could shadow the generated namespace.
    if (!/\bArcgenPlaywrightTypes\b/.test(text)) collect(file);
    let result = text;
    for (const [start, end, replacement] of edits.reverse())
        result = result.slice(0, start) + replacement + result.slice(end);
    process.stdout.write(JSON.stringify(result));
    return;
}
if (fixtureRoles) {
    const edits = [];
    const custom = new Set();
    function visit(node) {
        if (ts.isPropertyAccessExpression(node) && node.name.text === 'byRole') {
            const binding = fixturePage(declaration(node.expression));
            if (binding) {
                if (ts.isCallExpression(node.parent) && node.parent.expression === node) edits.push([binding, node.name]);
                else custom.add(binding);
            }
        }
        ts.forEachChild(node, visit);
    }
    visit(file);
    let result = text;
    for (const [binding, name] of edits.reverse()) {
        if (!custom.has(binding)) result = result.slice(0, name.getStart(file)) + 'getByRole' + result.slice(name.end);
    }
    process.stdout.write(JSON.stringify(result));
    return;
}
function callback(node) {
    return callable(node)?.body;
}

// getByRole normalizes surrounding whitespace even for exact names. Two
// consecutive assertions on the same page cannot distinguish only that padding.
function paddedRoleConflict(block) {
    if (!block || !ts.isBlock(block)) return false;
    let previous;
    for (const stmt of block.statements) {
        const prior = previous;
        previous = undefined;
        if (!ts.isExpressionStatement(stmt) || !ts.isAwaitExpression(stmt.expression)) continue;
        const call = stmt.expression.expression;
        if (!ts.isCallExpression(call) || !ts.isPropertyAccessExpression(call.expression)) continue;
        const matcher = call.expression;
        const present = matcher.name.text === 'toBeVisible' && !call.arguments.length;
        const absent = matcher.name.text === 'toHaveCount' && call.arguments.length === 1
            && ts.isNumericLiteral(call.arguments[0]) && call.arguments[0].text === '0';
        const assertion = matcher.expression;
        if ((!present && !absent) || !ts.isCallExpression(assertion) || fixtureName(assertion.expression) !== 'expect') continue;
        const loc = assertion.arguments[0];
        if (!loc || !ts.isCallExpression(loc) || !ts.isPropertyAccessExpression(loc.expression)
                || loc.expression.name.text !== 'getByRole' || !ts.isIdentifier(loc.expression.expression)) continue;
        const [role, opts] = loc.arguments;
        if (!role || !ts.isStringLiteralLike(role) || !opts || !ts.isObjectLiteralExpression(opts)
                || opts.properties.length !== 2 || !opts.properties.every(ts.isPropertyAssignment)) continue;
        const fields = new Map(opts.properties.map(p => [p.name.getText(file), p.initializer]));
        let name = fields.get('name');
        if (!name || fields.get('exact')?.kind !== ts.SyntaxKind.TrueKeyword) continue;
        let padded = false;
        if (ts.isTemplateExpression(name) && name.templateSpans.length === 1) {
            const suffix = name.templateSpans[0].literal.text;
            if (name.head.text.trim() || suffix.trim()) continue;
            padded = Boolean(name.head.text || suffix);
            name = name.templateSpans[0].expression;
        }
        if (!ts.isIdentifier(name)) continue;
        const key = JSON.stringify([loc.expression.expression.text, role.text, name.text]);
        if (prior?.key === key && prior.present !== present && prior.padded !== padded) return true;
        previous = {key, present, padded};
    }
    return false;
}
if (normalizer) {
    const normalize = require(normalizer);
    const normalized = normalize(ts, file, draft.sources, {fixtureName, declaration});
    process.stdout.write(JSON.stringify(normalized));
    return;
}
// In a stable outcome a visible record inside a collection also matches the same
// page-wide role locator. Compare only exact locators in straight-line observations.
function conflictingCounts(body) {
    if (!body || !ts.isBlock(body)) return false;
    const present = new Set(), absent = new Set();
    for (const statement of body.statements) {
        const awaited = ts.isExpressionStatement(statement) && statement.expression;
        const call = awaited && ts.isAwaitExpression(awaited) && awaited.expression;
        const matcher = call && ts.isCallExpression(call) && call.expression;
        const assertion = matcher && ts.isPropertyAccessExpression(matcher) && matcher.expression;
        let loc = assertion && ts.isCallExpression(assertion) && fixtureName(assertion.expression) === 'expect'
            && assertion.arguments[0];
        // Only cross a side-effect-free visibility or count assertion; any other statement
        // (including a navigation, variable assignment or helper) starts a new state.
        const count = loc && matcher.name.text === 'toHaveCount' && call.arguments.length === 1 && call.arguments[0];
        const visible = loc && matcher.name.text === 'toBeVisible' && !call.arguments.length;
        // Source IDs compile to locators annotated with Playwright's describe().
        while (loc && ts.isCallExpression(loc) && ts.isPropertyAccessExpression(loc.expression)
                && loc.expression.name.text === 'describe' && loc.arguments.length === 1
                && ts.isStringLiteralLike(loc.arguments[0])) loc = loc.expression.expression;
        if ((!visible && !(count && ts.isNumericLiteral(count))) || !pureLocator(loc)) {
            present.clear(); absent.clear(); continue;
        }
        if (!ts.isCallExpression(loc) || loc.expression.name.text !== 'getByRole') continue;
        const [role, opts] = loc.arguments;
        if (!role || !ts.isStringLiteralLike(role) || !opts || !ts.isObjectLiteralExpression(opts)
                || opts.properties.length !== 2) continue;
        const fields = new Map(opts.properties.map(p => [p.name.getText(file),
            ts.isShorthandPropertyAssignment(p) ? p.name : p.initializer]));
        const name = fields.get('name');
        if (fields.get('exact')?.kind !== ts.SyntaxKind.TrueKeyword || !name
                || !(ts.isIdentifier(name) || ts.isStringLiteralLike(name))) continue;
        const key = JSON.stringify([role.text, ts.isIdentifier(name), name.text]);
        const scoped = !ts.isIdentifier(loc.expression.expression);
        if (scoped && (visible || Number(count.text) > 0)) present.add(key);
        if (!scoped && count && Number(count.text) === 0) absent.add(key);
        if (present.has(key) && absent.has(key)) return true;
    }
    return false;
}
function pureLocator(node) {
    if (ts.isIdentifier(node)) return node.text === 'page';
    if (!ts.isCallExpression(node) || !ts.isPropertyAccessExpression(node.expression)
            || !['getByRole', 'getByText', 'describe'].includes(node.expression.name.text)) return false;
    function literal(arg) {
        return ts.isStringLiteralLike(arg) || ts.isIdentifier(arg) || arg.kind === ts.SyntaxKind.TrueKeyword
            || (ts.isObjectLiteralExpression(arg) && arg.properties.every(p => ts.isShorthandPropertyAssignment(p)
                || (ts.isPropertyAssignment(p) && ts.isIdentifier(p.name) && literal(p.initializer))));
    }
    return node.arguments.every(literal) && pureLocator(node.expression.expression);
}
function namedChoice(call) {
    if (!call || !ts.isCallExpression(call) || !ts.isPropertyAccessExpression(call.expression)) return;
    const access = call.expression;
    if (access.name.text === 'describe') return namedChoice(access.expression);
    const [role, options] = call.arguments;
    if (access.name.text !== 'getByRole' || !ts.isIdentifier(access.expression)
            || !role || !ts.isStringLiteralLike(role) || !options || !ts.isObjectLiteralExpression(options)) return;
    let name = options.properties.find(p => ts.isPropertyAssignment(p) && p.name.getText(file) === 'name')?.initializer;
    if (!name) return;
    const decl = declaration(name);
    if (decl && ts.isVariableDeclaration(decl) && (decl.parent.flags & ts.NodeFlags.Const)) name = decl.initializer;
    if (!name) return;
    const owner = {scope: access.expression.text, role: role.text};
    if (ts.isStringLiteralLike(name)) return {...owner, literal: name.text};
    if (ts.isTemplateExpression(name))
        return {...owner, prefix: name.head.text, suffix: name.templateSpans.at(-1).literal.text};
}
function differentChoices(a, b) {
    if (!a || !b || a.role !== b.role || a.scope !== b.scope) return false;
    if (a.literal === undefined) [a, b] = [b, a];
    if (a.literal === undefined) return false;
    if (b.literal !== undefined) return a.literal !== b.literal;
    return !a.literal.startsWith(b.prefix) || !a.literal.endsWith(b.suffix);
}
// Comparing literal values cannot observe an app outcome. Either side may hold the observation.
function constantValue(node) {
    if (!node) return true;
    if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)) return constantValue(node.expression);
    if (ts.isArrayLiteralExpression(node)) return node.elements.every(constantValue);
    if (ts.isObjectLiteralExpression(node)) return node.properties.every(p => ts.isPropertyAssignment(p)
        && !ts.isComputedPropertyName(p.name) && constantValue(p.initializer));
    return ts.isLiteralExpression(node) || [ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword, ts.SyntaxKind.NullKeyword].includes(node.kind);
}
const choices = require('./choice_draft.cjs')(ts, file, {declaration, fixturePage, fixtureName});
const browserBindings = require('./source_locator_bindings.cjs')(ts, file, {declaration, fixturePage, fixtureName});
const eventReview = require('./event_draft.cjs')(ts, file,
    {declaration, fixtureName, browserKind: browserBindings.kind});
const synchronousAssertion = require('./assertion_draft.cjs')(ts, file,
    {declaration, fixtureName, browserKind: browserBindings.kind});
const originalVisitAssertion = require('./visit_draft.cjs')(ts, {declaration, fixturePage, fixtureName});
function evidence(body) {
    const titles = [], visited = new Map();
    let parameters = new Map(), frames = 0;
    let checked = false, conflict = false, paddedConflict = false, wrongVisit = false, stepId;
    const unionActions = new Set();
    const pasteActions = new Set();
    const labelFields = new Set(), nativeFields = new Set();
    function follow(node, bindings = parameters) {
        if (!node || frames >= 256) return;
        const key = [...bindings].map(([decl, kind]) => decl.pos + ':' + kind).sort().join('|');
        const seen = visited.get(node) || new Set();
        if (seen.has(key)) return;
        seen.add(key); visited.set(node, seen); frames++;
        const previous = parameters;
        parameters = bindings;
        if (ts.isBlock(node)) walk(node);
        else { settled(node); walk(node); } // an expression-bodied callback returns its promise
        parameters = previous;
    }
    function followCall(target, args = [], fresh = false) {
        const fn = callable(target);
        if (!fn?.body) return;
        const bindings = new Map(parameters);
        fn.parameters.forEach((param, index) => {
            const known = ts.isIdentifier(param.name) && !param.dotDotDotToken
                && !param.initializer && !args.some(ts.isSpreadElement);
            bindings.set(param, known ? fresh && index === 0 ? 'page'
                : browserBindings.kind(args[index], new Set(), parameters) : 'unknown');
        });
        follow(fn.body, bindings);
    }
    function settled(node) {
        while (node && (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isNonNullExpression(node)))
            node = node.expression;
        if (!node || !ts.isCallExpression(node)) return;
        const fn = node.expression;
        if (fixtureName(fn) === 'pasteExternalText' && [2, 3, 4].includes(node.arguments.length)) {
            const command = node.arguments[2];
            const omitted = !command || command.kind === ts.SyntaxKind.NullKeyword
                || (ts.isIdentifier(command) && command.text === 'undefined');
            const key = node.arguments[3];
            if (!key) pasteActions.add(omitted ? 'shortcut' : 'menu');
            else if (omitted && ts.isStringLiteralLike(key)
                    && /^(?:(?:Control|Meta)\+(?:Shift\+)?|Shift\+(?:Control|Meta)\+)v$/.test(key.text))
                pasteActions.add('key:' + key.text);
        }
        if (['withFreshSession', 'withDirectVisit'].includes(fixtureName(fn)) && !node.questionDotToken
                && node.arguments.length === 2 && !node.arguments.some(ts.isSpreadElement)
                && browserBindings.kind(node.arguments[0], new Set(), parameters) === 'page') {
            if (fixtureName(fn) === 'withDirectVisit' && originalVisitAssertion(node)) wrongVisit = true;
            followCall(node.arguments[1], [], true);
        }
        // Reload is an action, not an assertion. Inspect the callback that the
        // trusted fixture actually runs on both sides of that action.
        if (fixtureName(fn) === 'expectAcrossReload' && !node.questionDotToken
                && node.arguments.length === 3 && !node.arguments.some(ts.isSpreadElement)
                && browserBindings.kind(node.arguments[0], new Set(), parameters) === 'page') followCall(node.arguments[2]);
        if (fixtureChecks.has(fixtureName(fn))) checked = true;
        if (ts.isPropertyAccessExpression(fn)) {
            const target = fn.expression;
            if (stepId && fn.name.text === 'click' && ts.isCallExpression(target) && ts.isPropertyAccessExpression(target.expression)
                    && target.expression.name.text === 'or') {
                const a = namedChoice(target.expression.expression), b = namedChoice(target.arguments[0]);
                if (differentChoices(a, b)) unionActions.add(stepId);
            }
            if (ts.isIdentifier(fn.expression) && fn.expression.text === 'Promise' && !declaration(fn.expression)
                    && fn.name.text === 'all' && node.arguments[0] && ts.isArrayLiteralExpression(node.arguments[0]))
                for (const item of node.arguments[0].elements) settled(item);
            if (fixtureName(fn.expression) === 'test' && fn.name.text === 'step') {
                const [title, run] = node.arguments;
                if (title && ts.isStringLiteralLike(title)) titles.push(title.text);
                const block = callback(run);
                if (title && ts.isStringLiteralLike(title) && /\b(?:trim(?:med|ming)?|(?:leading|trailing) (?:spaces?|whitespace))\b/i.test(title.text)
                        && !/\b(?:temporar\w*|disappears?|eventually|until)\b/i.test(title.text)
                        && paddedRoleConflict(block)) paddedConflict = true;
                if (title && ts.isStringLiteralLike(title) && /\bThen\b/i.test(title.text)
                        && /\b(?:remains?|stays?|is) (?:absent|excluded|missing) (?:from|in)\b/i.test(title.text)
                        && !/\b(?:eventually|disappears?|vanishes?|until)\b/i.test(title.text)
                        && conflictingCounts(block)) conflict = true;
                const previous = stepId;
                stepId = title && ts.isStringLiteralLike(title) ? title.text.split(/[\s:]/, 1)[0] : undefined;
                follow(block);
                stepId = previous;
            }
            if (/^to[A-Z]/.test(fn.name.text)) {
                let target = fn.expression;
                while (ts.isPropertyAccessExpression(target) && ['not','resolves','rejects'].includes(target.name.text))
                    target = target.expression;
                if (ts.isCallExpression(target)) {
                    const root = target.expression;
                    const fromFixture = fixtureName(root) === 'expect' || (ts.isPropertyAccessExpression(root)
                        && ['soft','poll'].includes(root.name.text) && fixtureName(root.expression) === 'expect');
                    let actual = target.arguments[0];
                    if (fromFixture && ts.isPropertyAccessExpression(root) && root.name.text === 'poll') {
                        const body = callback(actual);
                        if (body && !ts.isBlock(body)) actual = body;
                        else if (body?.statements.length === 1 && ts.isReturnStatement(body.statements[0]))
                            actual = body.statements[0].expression;
                    }
                    if (fromFixture && !(constantValue(actual) && node.arguments.every(constantValue))) checked = true;
                }
            }
        } else {
            const previous = stepId;
            stepId = undefined;
            if (!node.questionDotToken) followCall(fn, node.arguments);
            stepId = previous;
        }
    }
    function walk(node) {
        if (ts.isFunctionLike(node)) return;
        const labelField = choices.labelOnlySelection(node), nativeField = choices.nativeEvidence(node);
        if (labelField) labelFields.add(labelField);
        if (nativeField) nativeFields.add(nativeField);
        if (ts.isBlock(node)) {
            for (const statement of node.statements) {
                walk(statement);
                if (ts.isThrowStatement(statement) || ts.isReturnStatement(statement)) break;
            }
            return;
        }
        if (ts.isIfStatement(node) && [ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword].includes(node.expression.kind)) {
            const branch = node.expression.kind === ts.SyntaxKind.TrueKeyword ? node.thenStatement : node.elseStatement;
            if (branch) walk(branch);
            return;
        }
        if ((ts.isWhileStatement(node) && node.expression.kind === ts.SyntaxKind.FalseKeyword)
                || (ts.isForStatement(node) && node.condition?.kind === ts.SyntaxKind.FalseKeyword)) {
            if (node.initializer) walk(node.initializer);
            return;
        }
        // Nested calls may be in an unexecuted short-circuit/conditional arm.
        // Returned matchers and expression callbacks already pass through settled.
        if (ts.isExpressionStatement(node) && synchronousAssertion(node.expression)) checked = true;
        if (ts.isAwaitExpression(node) || ts.isReturnStatement(node)) settled(node.expression);
        ts.forEachChild(node, walk);
    }
    follow(body);
    const labelSelection = [...labelFields].some(field => !nativeFields.has(field));
    return {checked, titles, conflict, paddedConflict, wrongVisit, labelSelection, unionActions: [...unionActions],
        pasteActions: [...pasteActions], eventPayloads: eventReview(body)};
}
if (process.argv[2] === '--event-payloads') {
    const findings = {};
    function collect(statements) {
        for (const statement of statements) {
            const call = ts.isExpressionStatement(statement) && statement.expression;
            if (!call || !ts.isCallExpression(call)) continue;
            const fn = call.expression, [title, body] = call.arguments;
            if (fixtureName(fn) === 'test' && title && ts.isStringLiteralLike(title)) {
                const issues = eventReview(callback(call.arguments.at(-1)));
                if (issues.length) findings[title.text.split(/\s/, 1)[0]] = issues;
            } else if (ts.isPropertyAccessExpression(fn) && fixtureName(fn.expression) === 'test'
                    && fn.name.text === 'describe') {
                const block = callback(body);
                if (block && ts.isBlock(block)) collect(block.statements);
            }
        }
    }
    collect(file.statements);
    process.stdout.write(JSON.stringify(findings));
    return;
}
// Keep group setup, hooks and closing braces in their exact original positions.
// A bypass in shared code still rejects the entire module.
if (process.argv[2] === '--grouped-declarations') {
    const chunks = [];
    let end = 0;
    function collect(statements) {
        for (const statement of statements) {
            if (!ts.isExpressionStatement(statement) || !ts.isCallExpression(statement.expression)) continue;
            const call = statement.expression;
            const fn = call.expression, [title, body] = call.arguments;
            if (call.arguments.length !== 2 || !ts.isStringLiteralLike(title)
                    || !(ts.isArrowFunction(body) || ts.isFunctionExpression(body))) continue;
            if (fixtureName(fn) === 'test') {
                const {checked, titles} = evidence(body.body);
                chunks.push([null, text.slice(end, statement.getStart(file))],
                    [title.text.split(/\s/, 1)[0], statement.getText(file), checked, titles]);
                end = statement.end;
            } else if (ts.isPropertyAccessExpression(fn) && fixtureName(fn.expression) === 'test'
                    && fn.name.text === 'describe' && ts.isBlock(body.body)) {
                collect(body.body.statements);
            }
        }
    }
    collect(file.statements);
    chunks.push([null, text.slice(end)]);
    process.stdout.write(JSON.stringify(chunks));
    return;
}
const inheritedTests = new Set(splitDraft ? draft.sources.fixture_tests : []);
function testDeclaration(fn) {
    return fixtureName(fn) === 'test' || (ts.isIdentifier(fn)
        && inheritedTests.has(fn.text) && !declaration(fn));
}
for (const statement of file.statements) {
    const call = ts.isExpressionStatement(statement) && statement.expression;
    if (call && ts.isCallExpression(call) && testDeclaration(call.expression) && call.arguments.length >= 2
            && ts.isStringLiteralLike(call.arguments[0])) {
        const id = call.arguments[0].text.split(/\s/, 1)[0];
        if (!id || names.has(id)) process.exit(1);
        names.add(id);
        tests.push({id, start: statement.getStart(file), end: statement.end,
            ...evidence(callback(call.arguments[call.arguments.length - 1]))});
    } else if (tests.length && process.argv[2] !== '--actions') {
        // Shared code between tests has no unambiguous owner.
        process.exit(1);
    } else if (ts.isImportDeclaration(statement)
            && statement.moduleSpecifier.text === '../harness/acceptance_fixture.cjs'
            && !statement.importClause?.name && statement.importClause?.namedBindings
            && ts.isNamedImports(statement.importClause.namedBindings) && !statement.importClause.isTypeOnly) {
        for (const entry of statement.importClause.namedBindings.elements) {
            if (!entry.isTypeOnly) imports.push([entry.propertyName?.text ?? entry.name.text, entry.name.text]);
        }
    } else {
        importsOnly = false;
    }
}
if (!tests.length) process.exit(1);
const externalPastes = Object.fromEntries(tests.filter(t => t.pasteActions.length).map(t => [t.id, t.pasteActions]));
if (process.argv[2] === '--actions') {
    process.stdout.write(JSON.stringify(externalPastes));
    return;
}
const header = text.slice(0, tests[0].start);
const bodies = tests.map(({id, start}, i) => [id, text.slice(start, tests[i + 1]?.start ?? text.length)]);
// Decoded names, including free references, reserve bindings for added fixture imports.
// A text search misses escaped identifiers such as \u0065xpectExactText.
const identifiers = new Set();
function collectIdentifiers(node) {
    if (ts.isIdentifier(node)) identifiers.add(node.text);
    ts.forEachChild(node, collectIdentifiers);
}
collectIdentifiers(file);
function point(offset) {
    const p = file.getLineAndCharacterOfPosition(offset);
    return [p.line + 1, p.character + 1];
}
const ranges = tests.map(({id, start, end}) => [id, point(start), point(end)]);
const checked = tests.filter(test => test.checked).map(test => test.id);
const steps = Object.fromEntries(tests.map(({id, titles}) => [id, titles]));
const conflicts = tests.filter(test => test.conflict).map(test => test.id);
const paddedConflicts = tests.filter(test => test.paddedConflict).map(test => test.id);
const unionActions = Object.fromEntries(tests.filter(t => t.unionActions.length).map(t => [t.id, t.unionActions]));
const labelSelections = tests.filter(t => t.labelSelection).map(t => t.id);
const eventPayloads = Object.fromEntries(tests.filter(t => t.eventPayloads.length).map(t => [t.id, t.eventPayloads]));
const originalVisitAssertions = tests.filter(test => test.wrongVisit).map(test => test.id);
// Scan only trivia after a real declaration. Mark-shaped text inside a test,
// template or block comment is not proof that its declaration was completed.
const marked = tests.filter(({id, end}, i) => {
    const tail = text.slice(end, tests[i + 1]?.start ?? text.length);
    const scanner = ts.createScanner(ts.ScriptTarget.Latest, false, ts.LanguageVariant.Standard, tail);
    for (let token = scanner.scan(); token !== ts.SyntaxKind.EndOfFileToken; token = scanner.scan()) {
        if (token !== ts.SyntaxKind.SingleLineCommentTrivia) continue;
        const pos = end + scanner.getTokenPos();
        if (pos && text[pos - 1] !== '\n') continue;
        const match = /^\/\/ end-test (\S+)[ \t]*$/.exec(scanner.getTokenText());
        if (match?.[1] === id) return true;
    }
    return false;
}).map(t => t.id);
process.stdout.write(JSON.stringify({header, bodies, imports, importsOnly, identifiers: [...identifiers], ranges, checked, steps, conflicts, paddedConflicts, unionActions, externalPastes, labelSelections, eventPayloads, originalVisitAssertions, marked}));
