import type { Plugin } from "vite";
import ts from "typescript";

// The write-time normalizer can skip a module containing an explicit noValidate.
// Complete its policy per real JSX form without rewriting literals or app source.
export function normalizeForms(code: string, file = "file.tsx"): string {
  const source = ts.createSourceFile(file, code, ts.ScriptTarget.Latest, false, ts.ScriptKind.TSX);
  const diagnostics = (source as ts.SourceFile & { parseDiagnostics?: readonly ts.Diagnostic[] }).parseDiagnostics;
  if (diagnostics?.length) return code;
  const positions: number[] = [];
  const visit = (node: ts.Node): void => {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node))
        && ts.isIdentifier(node.tagName) && node.tagName.text === "form"
        && !node.attributes.properties.some(attribute => ts.isJsxAttribute(attribute)
          && ts.isIdentifier(attribute.name) && attribute.name.text === "noValidate")) {
      positions.push(node.tagName.end);
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  for (const position of positions.sort((a, b) => b - a))
    code = code.slice(0, position) + " noValidate" + code.slice(position);
  return code;
}

export default function jsxForms(): Plugin {
  return {
    name: "arc-jsx-forms",
    enforce: "pre",
    transform(code, id) {
      if (!/\.[jt]sx$/.test(id.split("?")[0]) || id.includes("/node_modules/")) return null;
      const normalized = normalizeForms(code, id);
      return normalized === code ? null : { code: normalized, map: null };
    },
  };
}
