import { readdirSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { normalizePath, type Plugin } from "vite";

// The ordinary production build already has the module graph, including lazy imports.
export default function pageModules(): Plugin {
  let root: string;
  let notice = "";
  return {
    name: "page-modules",
    apply: "build",
    configResolved(config) { root = config.root; },
    buildStart() { notice = ""; },
    writeBundle() {
      const dir = resolve(root, "src/pages");
      let files;
      try { files = readdirSync(dir, { recursive: true, withFileTypes: true }); }
      catch { return; } // A pages directory is optional.
      const loaded = new Set(Array.from(this.getModuleIds(), id => normalizePath(id.split("?")[0])));
      const missing = files
        .filter(file => file.isFile() && /\.[jt]sx$/.test(file.name) && !/\.(?:test|spec|stories)\.[jt]sx$/.test(file.name))
        .map(file => join(file.parentPath, file.name))
        .filter(file => !loaded.has(normalizePath(file)))
        .map(file => normalizePath(relative(dir, file))).sort();
      if (missing.length) {
        const names = missing.slice(0, 4).join(", ");
        notice = `This build did not import ${missing.length} of the modules under src/pages (${names}${missing.length > 4 ? ", ..." : ""}). Check how the intended pages are reached from the application.`;
      }
    },
    closeBundle() { if (notice) this.warn(notice); },
  };
}
