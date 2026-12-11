/**
 * ATLAS — Cross-Platform Electron Launcher
 * Strips ELECTRON_RUN_AS_NODE (which IDEs like VS Code set in subshells)
 * so Electron always boots as a genuine Desktop GUI application.
 */

import { spawn } from "child_process";
import { createRequire } from "module";

const require = createRequire(import.meta.url);
const electronBinary = require("electron");

const cleanEnv = { ...process.env };
delete cleanEnv.ELECTRON_RUN_AS_NODE;

const child = spawn(electronBinary, ["."], {
  stdio: "inherit",
  env: cleanEnv,
});

child.on("close", (code) => {
  process.exit(code ?? 0);
});
