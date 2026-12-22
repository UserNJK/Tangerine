import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The app loads the build as one HTML string (no file server, no port), so the
// build must be a single JS file and a single CSS file that Python can inline.
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: {
    outDir: "../citrusdesk/app/ui",
    emptyOutDir: true,
    modulePreload: false,
    cssCodeSplit: false,
    assetsInlineLimit: 100000000,
    rollupOptions: { output: { inlineDynamicImports: true } },
  },
});
