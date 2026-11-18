import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import jsxSpacing from "./jsx-spacing";

export default defineConfig({
  plugins: [jsxSpacing(), react(), tailwindcss()],
  server: { proxy: { "/api": "http://127.0.0.1:3000" } },
});
