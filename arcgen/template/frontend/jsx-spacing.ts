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

// "element": renders markup; "value": a plain value; "space": text or {" "} already separating; null: transparent.
function kind(child: ts.JsxChild): "element" | "value" | "space" | null {
  if (ts.isJsxText(child)) return child.containsOnlyTriviaWhiteSpaces ? (child.text.includes("\n") ? null : "space") : "space";
  if (ts.isJsxExpression(child)) {
    const expression = child.expression;
    if (!expression) return null;
    if (ts.isStringLiteralLike(expression)) return "space";
    return hasJsx(expression) ? "element" : "value";
  }
  return "element";
}

export function separations(code: string, file = "file.tsx"): number[] {
  const source = ts.createSourceFile(file, code, ts.ScriptTarget.Latest, false, ts.ScriptKind.TSX);
  const at: number[] = [];
  const visit = (node: ts.Node): void => {
    if (ts.isJsxElement(node) && ts.isIdentifier(node.openingElement.tagName)
        && TEXT_PARENTS.has(node.openingElement.tagName.text)) {
      let previous: "element" | "value" | "space" | null = null, end = 0, gap = false;
      for (const child of node.children) {
        const current = kind(child);
        if (current === null) {
          gap = gap || (ts.isJsxText(child) && child.text.includes("\n"));
          continue;
        }
        if (gap && current !== "space" && previous && previous !== "space"
            && (current === "element" || previous === "element")) at.push(end);
        previous = current;
        end = child.end;
        gap = false;
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return at;
}

export function separate(code: string, file = "file.tsx"): string {
  let result = code;
  for (const position of separations(code, file).sort((a, b) => b - a))
    result = result.slice(0, position) + '{" "}' + result.slice(position);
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
