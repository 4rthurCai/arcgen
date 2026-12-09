import type { Plugin } from "vite";
import ts from "typescript";
import normalize from "./jsx-forms.cjs";

// Also covers modules written before the parser was installed, without changing app source.
export function normalizeForms(code: string, file = "file.tsx"): string {
  return normalize(ts, code, file);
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
