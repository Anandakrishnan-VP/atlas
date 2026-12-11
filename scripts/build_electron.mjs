/**
 * ATLAS — Electron Desktop Bundle Builder
 * Bundles frontend/electron/main.ts and preload.ts into dist-electron/ via esbuild.
 */

import { build } from "esbuild";
import fs from "fs";
import path from "path";

const outDir = path.resolve(process.cwd(), "dist-electron");
if (!fs.existsSync(outDir)) {
  fs.mkdirSync(outDir, { recursive: true });
}

await Promise.all([
  build({
    entryPoints: ["frontend/electron/main.ts"],
    bundle: true,
    platform: "node",
    format: "cjs",
    external: ["electron"],
    outfile: "dist-electron/main.js",
  }),
  build({
    entryPoints: ["frontend/electron/preload.ts"],
    bundle: true,
    platform: "node",
    format: "cjs",
    external: ["electron"],
    outfile: "dist-electron/preload.js",
  }),
]);

console.log("[build:electron] Built dist-electron/main.js and preload.js");
