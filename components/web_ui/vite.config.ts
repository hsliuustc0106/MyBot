import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";
import { dirname, resolve } from "node:path";

const rootDir = dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  root: rootDir,
  base: "./",
  build: {
    outDir: resolve(rootDir, "../../tmp/web-ui"),
    emptyOutDir: true,
    sourcemap: false,
  },
});
