import type { Plugin } from "vite";
import ts from "typescript";

// JSX drops a line break between two elements, so <td><span>G1001</span>\n<span>Shanghai</span></td> reads
// "G1001Shanghai" in textContent, which tests read, while CSS shows the parts apart. Put the space back, as HTML would.
const TEXT_PARENTS = new Set(["a", "abbr", "address", "article", "aside", "b", "blockquote", "button", "caption",
  "dd", "div", "dt", "em", "figcaption", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "i", "label",
  "legend", "li", "main", "mark", "nav", "output", "p", "section", "small", "span", "strong", "summary", "td", "th",
  "time"]);

function hasJsx(node: ts.Node): boolean {
  return ts.isJsxElement(node) || ts.isJsxSelfClosingElement(node) || ts.isJsxFragment(node)
    || (ts.forEachChild(node, hasJsx) ?? false);
}

// Only native subtrees whose rendered children supply no text. Attributes can
// supply children; textarea, SVG text/title and custom components stay opaque.
const EMPTY_TAGS = new Set(["button", "span", "div", "svg", "g", "path", "rect", "circle", "ellipse",
  "line", "polygon", "polyline", "defs", "use", "clipPath", "mask", "marker", "pattern"]);
type Kind = "element" | "value" | "space" | "empty" | "optional";
type Item = { child: ts.JsxChild; kind: Kind; gap: boolean };
type Edit = { start: number; end: number; text: string };
const WRAPPER = "/*@arcgen-spacing*/";

function unwrap(node: ts.Expression): ts.Expression {
  while (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isNonNullExpression(node)
      || ts.isTypeAssertionExpression(node) || ts.isSatisfiesExpression(node)) node = node.expression;
  return node;
}

function booleanExpression(node: ts.Expression): boolean {
  node = unwrap(node);
  if (node.kind === ts.SyntaxKind.TrueKeyword || node.kind === ts.SyntaxKind.FalseKeyword
      || ts.isPrefixUnaryExpression(node) && node.operator === ts.SyntaxKind.ExclamationToken) return true;
  return ts.isBinaryExpression(node) && [ts.SyntaxKind.EqualsEqualsToken, ts.SyntaxKind.EqualsEqualsEqualsToken,
    ts.SyntaxKind.ExclamationEqualsToken, ts.SyntaxKind.ExclamationEqualsEqualsToken, ts.SyntaxKind.LessThanToken,
    ts.SyntaxKind.LessThanEqualsToken, ts.SyntaxKind.GreaterThanToken, ts.SyntaxKind.GreaterThanEqualsToken,
    ts.SyntaxKind.InKeyword, ts.SyntaxKind.InstanceOfKeyword].includes(node.operatorToken.kind);
}

function textFree(node: ts.Node): boolean {
  if (ts.isJsxExpression(node)) return !node.expression || textFree(node.expression);
  if (ts.isJsxText(node)) return node.text === "" || node.containsOnlyTriviaWhiteSpaces && node.text.includes("\n");
  if (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isNonNullExpression(node)
      || ts.isTypeAssertionExpression(node) || ts.isSatisfiesExpression(node)) return textFree(node.expression);
  if ([ts.SyntaxKind.TrueKeyword, ts.SyntaxKind.FalseKeyword, ts.SyntaxKind.NullKeyword].includes(node.kind)
      || ts.isVoidExpression(node)) return true;
  if (ts.isStringLiteralLike(node)) return node.text === "";
  if (ts.isConditionalExpression(node)) return textFree(node.whenTrue) && textFree(node.whenFalse);
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken)
    return booleanExpression(node.left) && textFree(node.right);
  if (ts.isJsxFragment(node)) return node.children.every(textFree);
  if (!ts.isJsxElement(node) && !ts.isJsxSelfClosingElement(node)) return false;
  const opening = ts.isJsxElement(node) ? node.openingElement : node;
  if (!ts.isIdentifier(opening.tagName) || !EMPTY_TAGS.has(opening.tagName.text)
      || opening.attributes.properties.some(p => ts.isJsxSpreadAttribute(p)
        || !ts.isIdentifier(p.name) || ["children", "dangerouslySetInnerHTML", "is", "ref", "contentEditable"].includes(p.name.text))) return false;
  return ts.isJsxSelfClosingElement(node) || node.children.every(textFree);
}

// "space" preserves authored text/spacing. Empty markup is transparent, whereas
// unknown && conditions can still render numeric 0/NaN in the pinned React 18.
function kind(child: ts.JsxChild, source: ts.SourceFile): Kind | null {
  if (ts.isJsxText(child)) return child.containsOnlyTriviaWhiteSpaces ? (child.text.includes("\n") ? null : "space") : "space";
  if (ts.isJsxExpression(child)) {
    const expression = child.expression;
    if (!expression) return null;
    if (source.text.slice(child.getStart(source), expression.getStart(source)).includes(WRAPPER)) return "space";
    if (ts.isStringLiteralLike(expression)) return "space";
    if (textFree(expression)) return "empty";
    const value = unwrap(expression);
    if (ts.isBinaryExpression(value) && value.operatorToken.kind === ts.SyntaxKind.AmpersandAmpersandToken
        && hasJsx(value.right) && textFree(value.right)) return "optional";
    return hasJsx(expression) ? "element" : "value";
  }
  return textFree(child) ? "empty" : "element";
}

function changes(code: string, file: string): Edit[] {
  const source = ts.createSourceFile(file, code, ts.ScriptTarget.Latest, false, ts.ScriptKind.TSX);
  const diagnostics = (source as ts.SourceFile & { parseDiagnostics?: readonly ts.Diagnostic[] }).parseDiagnostics;
  if (diagnostics?.length) return [];
  let edits: Edit[] = [];
  const word = (item?: Item) => !!item && item.kind !== "space";
  function slice(start: number, end: number): string {
    let text = code.slice(start, end);
    for (const edit of edits.filter(e => e.start >= start && e.end <= end).sort((a, b) => b.start - a.start))
      text = text.slice(0, edit.start - start) + edit.text + text.slice(edit.end - start);
    return text;
  }
  function group(children: Item[], left?: Item, right?: Item) {
    const gap = children.some(item => item.gap) || !!right?.gap;
    if (!gap) return;
    const optional = children.filter(item => item.kind === "optional");
    if (optional.length > 1) {
      // Coordinating several runtime values would require a new React child
      // group. Keep their existing sibling structure and previous spacing.
      const items = [...(left ? [left] : []), ...children, ...(right ? [right] : [])];
      for (let i = 1; i < items.length; i++) {
        const a = items[i - 1], b = items[i];
        if (b.gap && word(a) && word(b) && (hasJsx(a.child) || hasJsx(b.child)))
          edits.push({ start: a.child.end, end: a.child.end, text: '{" "}' });
      }
      return;
    }
    const bridge = word(left) && word(right) && (left!.kind === "element" || right!.kind === "element"
      || children.some(child => hasJsx(child.child)));
    const item = optional[0], index = children.indexOf(item);
    const before = item ? children.slice(0, index + 1).some(child => child.gap) : true;
    const after = !!right?.gap || children.slice(index + 1).some(child => child.gap);
    if (item) {
      const prefix = word(left) && before && !(bridge && before) ? " " : "";
      const suffix = word(right) && after && !(bridge && !before) ? " " : "";
      if (prefix || suffix) {
        const value = (item.child as ts.JsxExpression).expression!;
        const argument = slice(value.getStart(source), value.end);
        const start = item.child.getStart(source), end = item.child.end;
        edits = edits.filter(e => e.start < start || e.end > end);
        // The original expression is evaluated once, outside the parameter's
        // scope. Return an element unchanged as the same direct React sibling;
        // only numeric text acquires a separator. No Fragment or child array.
        edits.push({ start, end, text: `{${WRAPPER}((__arcV)=>typeof __arcV==="number"?${JSON.stringify(prefix)}+__arcV+${JSON.stringify(suffix)}:__arcV)((${argument}))}` });
      }
    }
    if (bridge) {
      const position = before ? left!.child.end : children.at(-1)!.child.end;
      edits.push({ start: position, end: position, text: '{" "}' });
    }
  }
  const visit = (node: ts.Node): void => {
    if (ts.isJsxExpression(node) && node.expression
        && source.text.slice(node.getStart(source), node.expression.getStart(source)).includes(WRAPPER)) return;
    ts.forEachChild(node, visit);
    if (ts.isJsxElement(node) && ts.isIdentifier(node.openingElement.tagName)
        && TEXT_PARENTS.has(node.openingElement.tagName.text)) {
      let previous: Item | undefined, pending: Item[] = [], gap = false;
      for (const child of node.children) {
        const current = kind(child, source);
        if (current === null) {
          gap = gap || (ts.isJsxText(child) && child.text.includes("\n"));
          continue;
        }
        const item = { child, kind: current, gap };
        gap = false;
        if (current === "empty" || current === "optional") pending.push(item);
        else {
          group(pending, previous, item);
          pending = [];
          previous = item;
        }
      }
      group(pending, previous);
    }
  };
  visit(source);
  return edits;
}

// Retained for callers interested in constant insertions. Optional-value groups
// also require a replacement, which separate() applies together with these edits.
export function separations(code: string, file = "file.tsx"): number[] {
  return changes(code, file).filter(edit => edit.start === edit.end).map(edit => edit.start);
}

export function separate(code: string, file = "file.tsx"): string {
  let result = code;
  for (const edit of changes(code, file).sort((a, b) => b.start - a.start))
    result = result.slice(0, edit.start) + edit.text + result.slice(edit.end);
  return result;
}

export default function jsxSpacing(): Plugin {
  return {
    name: "arc-jsx-spacing",
    enforce: "pre",
    transform(code, id) {
      if (!/\.[jt]sx$/.test(id.split("?")[0]) || id.includes("/node_modules/")) return null;
      try {
        const spaced = separate(code, id);
        return spaced === code ? null : { code: spaced, map: null };
      } catch {
        return null;
      }
    },
  };
}
