import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import jsxSpacing from "./jsx-spacing";
import jsxForms from "./jsx-forms";
import pageModules from "./page-modules";

export default defineConfig({
  plugins: [jsxForms(), jsxSpacing(), react(), tailwindcss(), pageModules()],
  server: { proxy: { "/api": "http://127.0.0.1:3000" } },
});
