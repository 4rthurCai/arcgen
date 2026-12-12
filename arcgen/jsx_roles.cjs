// Parse source with the generated app's pinned TypeScript. Never execute generated code.
const fs = require('node:fs');
const path = require('node:path');
const feedbackCopies = require('./jsx_feedback.cjs');
const bareRecordLine = require('./jsx_record_collection.cjs');
const queryView = require('./jsx_query_view.cjs');
const root = path.resolve(process.argv[2]);
const ts = require(path.join(root, 'node_modules/typescript'));
const copyPath = path.join(root, 'frontend/src/lib/source-copy.ts');
// The compiler writes a JSON object as a TypeScript constant. Never execute app code.
const copyText = fs.existsSync(copyPath) ? fs.readFileSync(copyPath, 'utf8') : '';
const copyMatch = /^export const uiText = (\{[\s\S]*\}) as const;\s*$/.exec(copyText);
const copy = copyMatch ? JSON.parse(copyMatch[1]) : {};
const result = [];
const review = process.argv[3] === '--review', feedbackReview = [];
const readReview = new Map();
let emptyRead, choiceReset;
const reviewEmpty = review && process.argv.includes('--empty-read');
const reviewChoice = review && process.argv.includes('--choice-reset');
const reviewIndexed = review && process.argv.includes('--indexed-actions'), indexedActions = [];
const reviewReadLinks = review && process.argv.includes('--read-links');
const reviewGuards = review && process.argv.includes('--guarded-actions');
const navigation = (reviewReadLinks || reviewGuards) && require('./jsx_navigation.cjs')(ts, root);
const rowArg = process.argv.indexOf('--row-actions');
const rowActions = review && rowArg >= 0 ? JSON.parse(process.argv[rowArg + 1]) : [];
const rowCandidates = new Map();
const reviewCurrent = process.argv.includes('--current');
const collectionsArg = process.argv.indexOf('--record-collections');
const collections = new Set(collectionsArg < 0 ? [] : JSON.parse(process.argv[collectionsArg + 1]));
const UNKNOWN = '\u0000';
const NAME_FROM_CONTENT = new Set(['button', 'cell', 'checkbox', 'columnheader', 'gridcell', 'heading', 'link',
  'menuitem', 'menuitemcheckbox', 'menuitemradio', 'option', 'radio', 'row', 'rowheader', 'switch', 'tab',
  'tooltip', 'treeitem']);
const normalize = s => s.replace(/\s+/g, ' ').trim();
const decode = s => s.replace(/&(#x[0-9a-f]+|#\d+|amp|lt|gt|quot|apos|nbsp);/gi, (_, n) =>
  n[0] === '#' ? String.fromCodePoint(parseInt(n.slice(n[1] === 'x' ? 2 : 1), n[1] === 'x' ? 16 : 10))
    : ({amp:'&',lt:'<',gt:'>',quot:'"',apos:"'",nbsp:' '})[n]);
const combine = (a, b) => [...new Set(a.flatMap(x => b.map(y => x + y)))].slice(0, 64);

function inspect(filename) {
  const source = fs.readFileSync(filename, 'utf8');
  const sf = ts.createSourceFile(filename, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const variables = new Map(), copyImports = new Map(), routerLinks = new Map(), imports = new Map(), elements = [];
  const widgetBindings = new Map();
  const tagOf = node => node.openingElement || node;
  const tagName = node => tagOf(node).tagName.getText(sf);
  let stateChecker;
  function checker() {
    if (!stateChecker) {
      // Bind this file only. Imported types and untyped props may be unknown.
      const options = {noResolve:true, noLib:true, strictNullChecks:true, jsx:ts.JsxEmit.Preserve};
      const host = ts.createCompilerHost(options);
      host.getSourceFile = name => name === filename ? sf : undefined;
      stateChecker = ts.createProgram([filename], options, host).getTypeChecker();
    }
    return stateChecker;
  }
  function currentValues(initializer) {
    if (!initializer) return ['true'];
    if (ts.isStringLiteral(initializer)) return [decode(initializer.text)];
    if (!ts.isJsxExpression(initializer) || !initializer.expression) return [];
    const type = checker().getTypeAtLocation(initializer.expression);
    const possible = type.isUnion() ? type.types : [type];
    return possible.flatMap(t => {
      if (t.isStringLiteral() || t.isNumberLiteral()) return [String(t.value)];
      if (t.flags & ts.TypeFlags.BooleanLiteral) return [stateChecker.typeToString(t)];
      return [];
    });
  }
  function values(node, seen = new Set()) {
    if (!node) return [''];
    if (ts.isElementAccessExpression(node) && copyImports.has(node.expression.getText(sf))
        && checker().getSymbolAtLocation(node.expression)?.declarations?.includes(copyImports.get(node.expression.getText(sf)))
        && ts.isStringLiteralLike(node.argumentExpression)) {
      const key = node.argumentExpression.text;
      return [Object.hasOwn(copy, key) ? copy[key] : UNKNOWN];
    }
    if (ts.isStringLiteralLike(node) || ts.isNumericLiteral(node)) return [decode(node.text)];
    if (ts.isJsxText(node)) return [decode(node.text.replace(/\s+/g, ' '))];
    if (ts.isJsxExpression(node)) return node.expression ? values(node.expression, seen) : [''];
    if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node)) return values(node.expression, seen);
    if (ts.isConditionalExpression(node)) return [...values(node.whenTrue, seen), ...values(node.whenFalse, seen)];
    if (ts.isTemplateExpression(node)) {
      let out = [node.head.text];
      for (const span of node.templateSpans) out = combine(combine(out, values(span.expression, seen)), [span.literal.text]);
      return out;
    }
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken)
      return combine(values(node.left, seen), values(node.right, seen));
    if (ts.isIdentifier(node) && variables.has(node.text) && !seen.has(node.text))
      return values(variables.get(node.text), new Set([...seen, node.text]));
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) {
      if (attribute(node, 'aria-hidden').includes('true')) return [''];
      return children(node);
    }
    if (ts.isJsxFragment(node)) return node.children.reduce((a, b) => combine(a, values(b, seen)), ['']);
    return [UNKNOWN];
  }
  function constant(node, seen = new Set()) {
    if (!node || seen.has(node)) return undefined;
    if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isSatisfiesExpression(node))
      return constant(node.expression, new Set([...seen, node]));
    if (!ts.isIdentifier(node)) return node;
    const declaration = checker().getSymbolAtLocation(node)?.valueDeclaration;
    if (!declaration || !ts.isVariableDeclaration(declaration) || !declaration.initializer
        || !(declaration.parent.flags & ts.NodeFlags.Const)) return undefined;
    return constant(declaration.initializer, new Set([...seen, node, declaration]));
  }
  function attribute(node, name) {
    const item = tagOf(node).attributes.properties.find(p => ts.isJsxAttribute(p) && p.name.text === name);
    return item ? (item.initializer ? values(item.initializer) : ['true']) : [];
  }
  function children(node) {
    return (node.children || []).reduce((a, b) => combine(a, values(b)), ['']);
  }
  function isTextChild(node) {
    if (!node || ts.isJsxText(node) || ts.isStringLiteralLike(node)) return true;
    if (ts.isJsxExpression(node) || ts.isParenthesizedExpression(node)) return isTextChild(node.expression);
    return ts.isConditionalExpression(node) && isTextChild(node.whenTrue) && isTextChild(node.whenFalse);
  }
  const checkRead = ((reviewEmpty && !emptyRead) || (reviewChoice && !choiceReset)) &&
    !sf.parseDiagnostics.length && source.includes('lib/api') && source.includes('useEffect') &&
    source.includes('useState') && source.includes('.then');
  const checkEmpty = checkRead && reviewEmpty && !emptyRead && source.includes('.length');
  const checkChoice = checkRead && reviewChoice && !choiceReset && source.includes('===');
  const responses = [], emptyViews = [], updates = [];
  function visit(node) {
    if (checkChoice && ts.isCallExpression(node) && ts.isIdentifier(node.expression) && !node.questionDotToken &&
        node.arguments.length === 1 && ts.isArrowFunction(node.arguments[0]) &&
        !ts.isBlock(node.arguments[0].body)) updates.push(node);
    if (checkEmpty) {
      if (ts.isIfStatement(node) && node.elseStatement && ts.isPropertyAccessExpression(node.expression) &&
          node.expression.name.text === 'ok') responses.push(node);
      if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsEqualsEqualsToken &&
          ts.isNumericLiteral(node.right) && node.right.text === '0' && ts.isPropertyAccessExpression(node.left) &&
          node.left.name.text === 'length' && ts.isConditionalExpression(node.parent) &&
          node.parent.condition === node) emptyViews.push(node);
    }
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && node.initializer)
      variables.set(node.name.text, node.initializer);
    if (ts.isImportDeclaration(node) && node.importClause && ts.isStringLiteral(node.moduleSpecifier)) {
      if (node.importClause.name) imports.set(node.importClause.name.text, node.moduleSpecifier.text);
      const bindings = node.importClause.namedBindings;
      if (bindings && ts.isNamedImports(bindings)) for (const x of bindings.elements) {
        imports.set(x.name.text, node.moduleSpecifier.text);
        const sourcePath = path.resolve(path.dirname(filename), node.moduleSpecifier.text).replace(/\.[jt]s$/, '');
        if ((x.propertyName || x.name).text === 'uiText' && sourcePath + '.ts' === copyPath)
          copyImports.set(x.name.text, x);
        if ((x.propertyName || x.name).text === 'Link'
            && sourcePath.replace(/\.tsx$/, '') === path.join(root, 'frontend/src/lib/router'))
          routerLinks.set(x.name.text, x);
        if (!x.isTypeOnly && !node.importClause.isTypeOnly) {
          const modulePath = sourcePath.replace(/\.tsx$/, '');
          const symbol = (x.propertyName || x.name).text;
          if (symbol === 'ModalDialog' && modulePath === path.join(root, 'frontend/src/lib/dialog'))
            widgetBindings.set(x.name.text, {binding:x, role:'dialog'});
          if (symbol === 'ChoiceField' && modulePath === path.join(root, 'frontend/src/lib/choice'))
            widgetBindings.set(x.name.text, {binding:x, role:'combobox'});
        }
      }
    }
    if (ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node)) elements.push(node);
    ts.forEachChild(node, visit);
  }
  visit(sf);
  if (responses.length && emptyViews.length) {
    const hint = require('./jsx_empty_read.cjs')(ts, sf, checker(), root, responses, emptyViews);
    if (hint) emptyRead = path.relative(root, filename) + ':' + hint.write + ' and :' + hint.view +
      ' writes an empty collection on a non-OK GET and has a zero-length JSX branch on that state. ' +
      'Compare a successful empty read with a simulated error (hold-get, wait-get, release-get 503). ' +
      'Check for separate error UI and stale links while pending. Respect disclosure rules.';
  }
  function widgetRole(node) {
    const widget = widgetBindings.get(tagName(node));
    if (widget && checker().getSymbolAtLocation(tagOf(node).tagName)?.declarations?.includes(widget.binding))
      return widget.role;
  }
  if (updates.length) {
    const hint = require('./jsx_choice_reset.cjs')(ts, sf, checker(), root, elements, widgetRole, updates);
    if (hint) choiceReset = path.relative(root, filename) + ':' + hint.write + ' and :' + hint.field +
      ' may reset an explicit choice to a GET result. If the initial value is selectable, choose it ' +
      'with a different server default. Trace the submitted value and response before changing server rules. ' +
      'Keep initialization separate. Verify the saved choice after reload. A pending change must not ' +
      'submit the previous preview.';
  }
  const isModalDialog = node => widgetRole(node) === 'dialog';
  function role(node) {
    const explicit = attribute(node, 'role')[0];
    if (explicit && explicit !== UNKNOWN) return explicit;
    const tag = tagName(node), type = attribute(node, 'type')[0] || 'text';
    if (tag === 'button') return 'button';
    if (routerLinks.has(tag) || (tag === 'a' && attribute(node, 'href').length)) return 'link';
    // As browsers do: a password input has no role (sources say textbox, so it needs role="textbox").
    if (tag === 'input') return ({checkbox:'checkbox',radio:'radio',number:'spinbutton',range:'slider',
      search:'searchbox',submit:'button',button:'button',reset:'button',hidden:null,password:null})[type]
      ?? (type === 'hidden' || type === 'password' ? null : 'textbox');
    if (tag === 'textarea') return 'textbox';
    if (tag === 'select') return attribute(node, 'multiple').length ? 'listbox' : 'combobox';
    if (tag === 'section' && (attribute(node, 'aria-label').length || attribute(node, 'aria-labelledby').length)) return 'region';
    if (tag === 'dialog') return 'dialog';
    if (widgetBindings.has(tag)) return widgetRole(node) ?? null;
    if (/^h[1-6]$/.test(tag)) return 'heading';
    return ({img:'img',option:'option',nav:'navigation',main:'main'})[tag] || null;
  }
  function names(node, actualRole) {
    let out = attribute(node, 'aria-label');
    if (out.length) return out;
    const ids = attribute(node, 'aria-labelledby')[0];
    if (ids && !ids.includes(UNKNOWN)) {
      out = [''];
      for (const id of ids.split(/\s+/)) {
        const label = elements.find(e => attribute(e, 'id').includes(id));
        out = combine(out, label ? children(label).map(s => s + ' ') : [UNKNOWN]);
      }
      return out;
    }
    const tag = tagName(node);
    if (['input', 'textarea', 'select'].includes(tag) || widgetRole(node) === 'combobox') {
      const id = attribute(node, 'id')[0];
      const label = elements.find(e => tagName(e) === 'label' && id && attribute(e, 'htmlFor').includes(id));
      if (label) return children(label);
      let parent = node.parent;
      while (parent && !ts.isFunctionLike(parent)) {
        if (ts.isJsxElement(parent) && tagName(parent) === 'label') return children(parent);
        parent = parent.parent;
      }
      return actualRole === 'button' ? attribute(node, 'value') : [];
    }
    if (tag === 'img') return attribute(node, 'alt');
    // Playwright, like ARIA, names status/alert/region/dialog/... only from aria-label(ledby), never text.
    if (actualRole && !NAME_FROM_CONTENT.has(actualRole)) return [];
    return children(node);
  }
  const feedbackElements = [];
  let menuButtonLine;
  for (const node of elements) {
    let parent = node, hidden = false;
    while (parent) {
      if ((ts.isJsxElement(parent) || ts.isJsxSelfClosingElement(parent)) &&
          (attribute(parent, 'aria-hidden').includes('true') || attribute(parent, 'hidden').includes('true')))
        hidden = true;
      parent = parent.parent;
    }
    if (hidden) continue;
    const actualRole = role(node), candidates = names(node, actualRole).map(normalize);
    if (reviewIndexed && !sf.parseDiagnostics.length && indexedActions.length < 32
        && candidates.length === 1 && candidates[0] && !candidates[0].includes(UNKNOWN)
        && ['button', 'link'].includes(actualRole)
        && require('./jsx_indexed_action.cjs')(ts, node, checker, routerLinks, actualRole)) {
      indexedActions.push({file:path.relative(root, filename),
        line:sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1, role:actualRole, name:candidates[0]});
    }
    let bareRecords;
    if (collections.size && !tagOf(node).attributes.properties.some(ts.isJsxSpreadAttribute)) {
      const scopeNames = tagName(node) === 'Region' ? attribute(node, 'name')
        : ['region', 'group', 'list', 'table'].includes(actualRole) ? candidates : [];
      if (scopeNames.length === 1 && collections.has(scopeNames[0])) {
        const line = bareRecordLine(ts, node, sf);
        if (line) bareRecords = {name: scopeNames[0], line};
      }
    }
    if (review && ts.isJsxElement(node) && (actualRole === 'alert'
        || !actualRole && ['p', 'span', 'div'].includes(tagName(node)))) {
      let concealed = false;
      for (let ancestor = node; ancestor && !ts.isFunctionLike(ancestor); ancestor = ancestor.parent) {
        if (!ts.isJsxElement(ancestor)) continue;
        const classes = attribute(ancestor, 'className');
        // Responsive/conditional classes and clipped accessible text need runtime review.
        if (classes.length === 1 && ['hidden', 'invisible'].includes(classes[0].trim())) concealed = true;
      }
      if (!concealed) feedbackElements.push(node);
    }
    if (review && !menuButtonLine && tagName(node) === 'button'
        && !tagOf(node).attributes.properties.some(ts.isJsxSpreadAttribute)) {
      const attr = tagOf(node).attributes.properties.find(p => ts.isJsxAttribute(p) && p.name.text === 'role');
      const expr = attr?.initializer?.expression;
      const implicit = branch => branch.kind === ts.SyntaxKind.NullKeyword || ts.isIdentifier(branch) && branch.text === 'undefined';
      const native = !attr || attribute(node, 'role').includes('button') || (expr && ts.isConditionalExpression(expr) &&
        (implicit(expr.whenTrue) || implicit(expr.whenFalse)));
      let owner = node.parent;
      while (owner && !ts.isJsxElement(owner)) owner = owner.parent;
      if (native && owner && attribute(owner, 'role').includes('menu'))
        menuButtonLine = sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1;
    }
    // A caption can start a wrapper or be a plain inline sibling of its value.
    let readout;
    if (review && actualRole === 'status' && ts.isJsxElement(node.parent)) {
      const siblings = node.parent.children.filter(c => !ts.isJsxText(c) || normalize(c.text));
      const prior = siblings[siblings.indexOf(node) - 1];
      if (siblings[1] === node && ts.isJsxText(siblings[0]) && siblings.slice(2).every(ts.isJsxText)
          && ts.isJsxElement(node.parent.parent)) {
        readout = {caption: normalize(decode(siblings[0].text)), group: node.parent.parent.getStart(sf)};
      } else if (prior && ts.isJsxElement(prior) && ['span', 'b', 'strong', 'small'].includes(tagName(prior))
          && prior.children.length === 1 && ts.isJsxText(prior.children[0])
          && tagOf(prior).attributes.properties.every(p => ts.isJsxAttribute(p) && p.name.text === 'className')
          && attribute(prior, 'className').every(v => !v.includes(UNKNOWN) && !/\b(?:hidden|invisible|sr-only)\b/.test(v))) {
        readout = {caption: normalize(decode(prior.children[0].text)), group: node.parent.getStart(sf)};
      }
    }
    const props = tagOf(node).attributes.properties.filter(ts.isJsxAttribute)
      .flatMap(p => values(p.initializer)).filter(s => s && !s.includes(UNKNOWN));
    // A wrapper's label prop can name its rendered control, but only the DOM proves the role.
    const wrapperLabels = [];
    if (!actualRole && /^[A-Z]/.test(tagName(node))) {
      const labels = [...attribute(node, 'label'), ...attribute(node, 'aria-label')];
      if (node.children?.every(isTextChild)) labels.push(...children(node));
      wrapperLabels.push(...labels.map(normalize).filter(s => s && !s.includes(UNKNOWN)));
    }
    const optionLabels = [];
    const options = tagOf(node).attributes.properties.findLast(p => ts.isJsxSpreadAttribute(p)
      || ts.isJsxAttribute(p) && p.name.text === 'options');
    const optionsExpr = options && ts.isJsxAttribute(options) ? constant(options.initializer?.expression) : undefined;
    if ((!actualRole || widgetRole(node) === 'combobox') && /^[A-Z]/.test(tagName(node))
        && optionsExpr && ts.isArrayLiteralExpression(optionsExpr)) {
      for (const item of optionsExpr.elements) {
        if (ts.isObjectLiteralExpression(item) && item.properties.some(p =>
            ts.isSpreadAssignment(p) || p.name && ts.isComputedPropertyName(p.name))) continue;
        const property = ts.isObjectLiteralExpression(item) ? item.properties.findLast(p => p.name?.text === 'label') : undefined;
        const label = constant(ts.isObjectLiteralExpression(item)
          ? property && ts.isPropertyAssignment(property) ? property.initializer : undefined : item);
        if (label && (ts.isStringLiteralLike(label) || ts.isElementAccessExpression(label)))
          optionLabels.push(...values(label).map(normalize).filter(s => s && !s.includes(UNKNOWN)));
      }
    }
    const regionNames = [];
    if (tagName(node) === 'h1') {
      for (let ancestor = node.parent; ancestor && !ts.isFunctionLike(ancestor); ancestor = ancestor.parent) {
        if (ts.isJsxElement(ancestor) && role(ancestor) === 'region')
          regionNames.push(...names(ancestor, 'region').map(normalize).filter(name => name && !name.includes(UNKNOWN)));
      }
    }
    // A later spread may supply the actual state. Ignore arbitrary custom-component props.
    const domProps = /^[a-z][\w-]*$/.test(tagName(node)) || routerLinks.has(tagName(node));
    const guarded = reviewGuards && !sf.parseDiagnostics.length && candidates.length === 1 &&
      !candidates[0].includes(UNKNOWN) && ['button', 'link'].includes(actualRole) &&
      !tagOf(node).attributes.properties.some(ts.isJsxSpreadAttribute) && navigation.conditionalAction(node) &&
      (['a', 'button'].includes(tagName(node)) || (routerLinks.has(tagName(node)) &&
        checker().getSymbolAtLocation(tagOf(node).tagName)?.declarations?.includes(routerLinks.get(tagName(node)))));
    const state = reviewCurrent && domProps && tagOf(node).attributes.properties.findLast(p =>
      ts.isJsxSpreadAttribute(p) || (ts.isJsxAttribute(p) && p.name.text === 'aria-current'));
    const templates = [...new Set(candidates)].filter(s => s !== UNKNOWN && s.includes(UNKNOWN))
      .map(s => s.split(UNKNOWN)).filter(parts => parts.length === 2);
    result.push({file:path.relative(root, filename).split(path.sep).join('/'),
      line:sf.getLineAndCharacterOfPosition(node.getStart(sf)).line + 1, tag:tagName(node), role:actualRole,
      names:[...new Set(candidates.filter(s => s && !s.includes(UNKNOWN)))],
      dynamic:candidates.some(s => s.includes(UNKNOWN)), prop_names:props,
      ...(wrapperLabels.length ? {wrapper_labels:wrapperLabels} : {}),
      ...(optionLabels.length ? {option_labels:optionLabels} : {}),
      ...(templates.length ? {name_templates:templates} : {}),
      ...(state && ts.isJsxAttribute(state) ? {aria_current:currentValues(state.initializer)} : {}),
      ...(readout ? {readout} : {}),
      ...(guarded ? {guarded:true} : {}),
      ...(bareRecords ? {bare_records:bareRecords} : {}),
      ...(regionNames.length ? {region_names:regionNames} : {}),
      import_path:imports.get(tagName(node)) || null});
  }
  // Review messages are separate from role/name evidence consumed by the binding checks.
  if (reviewReadLinks && /<nav\b|<(?:Loading|Spinner|Skeleton|LoadingIndicator)\b/.test(source))
    navigation.inspect(sf, checker);
  if (rowActions.length && source.includes('.map') && !sf.parseDiagnostics.length) {
    require('./jsx_row_actions.cjs')(ts, sf, elements, checker, routerLinks, rowActions, rowCandidates,
      path.relative(root, filename));
  }
  if (reviewReadLinks && readReview.size < 2 && source.includes('useEffect') && source.includes('useState')
      && source.includes('lib/api') && source.includes('.then')) {
    const reads = require('./jsx_read_links.cjs')(ts, sf, checker(), root, readReview);
    for (const read of reads) readReview.set(read.kind, path.relative(root, filename) + ':' + read.line + ' and :' + read.link +
      ' GET effect depends on ' + read.key + ' and updates ' + read.state + ' used in link destinations. ' +
      'If scope changes, use observe-href during a held GET and check after denial. Hide results from prior identities ' +
      'or selections immediately. Canceling late replies alone does not clear displayed state.');
  }
  if (review && source.includes('useSearchParams') && source.includes('useEffect')) {
    const view = queryView(ts, sf, checker());
    if (view) feedbackReview.push(path.relative(root, filename) + ':' + view.line +
      ' copies a URL query into ' + view.field + ' after rendering. If the URL selects the visible view, ' +
      'render it from the current query so the old view cannot take input after navigation. Keep local drafts separate.');
  }
  if (menuButtonLine) feedbackReview.push(path.relative(root, filename) + ':' + menuButtonLine +
    ' can render a plain button directly inside an ARIA menu. Check the rendered command role. Use a menu item ' +
    'for a menu command, preserving any explicit role in the source.');
  for (const {field, page, dialog, plain} of feedbackCopies(ts, feedbackElements, role, tagName, sf, isModalDialog, checker)) {
    feedbackReview.push(path.relative(root, filename) + ':' + page[0] + ' and :' + dialog[0] +
      ' render {' + field + '} in ' + (plain ? 'page text and dialog text' : 'a page alert and a dialog alert') +
      '. Check both after a rejected submission. If this is feedback, render it in its active surface ' +
      'unless the source explicitly requests both copies. Repeated record values alone are not an error.');
  }
}
function walk(directory) {
  for (const entry of fs.readdirSync(directory, {withFileTypes:true})) {
    const filename = path.join(directory, entry.name);
    if (reviewReadLinks && !entry.isDirectory()) navigation.paths.add(filename);
    if (entry.isDirectory()) walk(filename);
    else if (/\.[jt]sx$/.test(entry.name)) inspect(filename);
  }
}
walk(path.join(root, 'frontend/src'));
const rowAction = [...rowCandidates.values()].find(row => row.finding)?.finding;
process.stdout.write(JSON.stringify(review ? {elements: result, rowAction, emptyRead, choiceReset, indexedActions,
  navigation: reviewReadLinks ? navigation.findings() : [],
  feedback: [...feedbackReview, ...readReview.values()].slice(0, 8)} : result));
