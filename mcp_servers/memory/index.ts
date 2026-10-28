/**
 * ATLAS — Memory MCP Server Bridge
 * Phase: 6
 * Role: Bridges stdio to Python-based ChromaDB persistent memory server
 */

import { spawn } from "child_process";
import path from "path";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const pythonScript = path.join(__dirname, "server.py");
const pythonCmd = process.platform === "win32" ? "python" : "python3";

const child = spawn(pythonCmd, ["-u", pythonScript], {
  stdio: ["inherit", "inherit", "inherit"],
  env: process.env,
});

child.on("exit", (code) => {
  process.exit(code || 0);
});
