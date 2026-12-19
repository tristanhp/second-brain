import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const API = ["/auth", "/notes", "/search", "/ask", "/tokens", "/oauth", "/health"];

export default defineConfig({
  base: "/static/",
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "../src/second_brain/web/static",
    emptyOutDir: true,
    // Fonts and images stay files: the page's policy allows no `data:` fonts.
    assetsInlineLimit: 0,
    modulePreload: { polyfill: false },
    rolldownOptions: {
      // `forms.css` styles the server-rendered login and consent pages, so its name is fixed.
      input: { main: "index.html", forms: "src/forms.css" },
      output: {
        assetFileNames: (asset) =>
          asset.names.includes("forms.css") ? "forms.css" : "assets/[name]-[hash][extname]",
      },
    },
  },
  // `npm run dev` serves the page and passes the API to a local app.
  server: { proxy: Object.fromEntries(API.map((path) => [path, "http://localhost:8000"])) },
});
