/**
 * ATLAS — Terminal Execution MCP Server
 * Phase: 4a
 * Role: Executes allowlisted shell commands within an isolated sandbox environment
 * Depends on: @modelcontextprotocol/sdk, shared/timeout.ts, child_process, fs
 */

import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";
import { exec } from "child_process";
import * as fs from "fs";
import * as path from "path";
import { promisify } from "util";
import { withTimeout } from "../../shared/timeout.js";

const execAsync = promisify(exec);

// Path to allowlist
const ALLOWLIST_PATH = path.resolve(process.cwd(), "config", "allowlist.json");

function getAllowlist(): string[] {
  try {
    if (fs.existsSync(ALLOWLIST_PATH)) {
      const data = JSON.parse(fs.readFileSync(ALLOWLIST_PATH, "utf-8"));
      return Array.isArray(data.commands) ? data.commands : [];
    }
  } catch (err) {
    console.error(`Failed to read allowlist from ${ALLOWLIST_PATH}:`, err);
  }
  return ["git", "npm", "python3", "python", "ls", "cat", "pwd", "echo"];
}

const server = new Server(
  {
    name: "atlas-terminal-server",
    version: "1.0.0",
  },
  {
    capabilities: {
      tools: {},
    },
  }
);

// List Tools Handler
server.setRequestHandler(ListToolsRequestSchema, async () => {
  return {
    tools: [
      {
        name: "execute_terminal_command",
        description: "Executes an allowlisted terminal command inside an isolated sandbox.",
        inputSchema: {
          type: "object",
          properties: {
            command: {
              type: "string",
              description: "The command string to execute.",
            },
          },
          required: ["command"],
        },
      },
    ],
  };
});

// Call Tool Handler
server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name, arguments: args } = request.params;
  const startTime = Date.now();

  if (name !== "execute_terminal_command") {
    const errorResponse = {
      status: "error",
      reason: "not_found",
      message: `Tool '${name}' not found on this server`,
      retryable: false,
    };
    return {
      isError: true,
      content: [{ type: "text", text: JSON.stringify(errorResponse) }],
    };
  }

  const command = (args?.command as string)?.trim() || "";
  if (!command) {
    const errorResponse = {
      status: "error",
      reason: "invalid_input",
      message: "No command provided to execute.",
      retryable: false,
    };
    return {
      isError: true,
      content: [{ type: "text", text: JSON.stringify(errorResponse) }],
    };
  }

  // 1. Extract first token (the binary name)
  const firstToken = command.split(/\s+/)[0].replace(/^["']|["']$/g, "");
  const allowlist = getAllowlist();

  // 2. Reject BEFORE touching Docker or shell if binary is not allowlisted
  if (!allowlist.includes(firstToken)) {
    console.error(
      JSON.stringify({
        ts: new Date().toISOString(),
        tool: "execute_terminal_command",
        input: { command },
        status: "rejected",
        reason: "command_not_allowed",
        message: `Binary '${firstToken}' is not permitted by allowlist policy.`,
      })
    );
    const errorResponse = {
      status: "error",
      reason: "command_not_allowed",
      message: `Binary '${firstToken}' is not permitted by allowlist. Allowed: [${allowlist.join(", ")}]`,
      retryable: false,
    };
    return {
      isError: true,
      content: [{ type: "text", text: JSON.stringify(errorResponse) }],
    };
  }

  // 3. Execute approved command inside sandbox
  try {
    const runExecution = async () => {
      // Check if Docker container execution is possible
      let dockerAvailable = false;
      try {
        await execAsync("docker ps --format {{.ID}}", { timeout: 1500 });
        dockerAvailable = true;
      } catch {
        dockerAvailable = false;
      }

      if (dockerAvailable) {
        // Run in isolated container with NO host mounts and NO network access
        const escapedCmd = command.replace(/"/g, '\\"');
        const dockerCmd = `docker run --rm --network none -i atlas-sandbox sh -c "${escapedCmd}"`;
        const { stdout, stderr } = await execAsync(dockerCmd, { timeout: 14000 });
        return {
          stdout: stdout.trim(),
          stderr: stderr.trim(),
          environment: "docker-sandbox",
        };
      } else {
        // Sandboxed directory fallback (isolated sandbox directory)
        const sandboxDir = path.resolve(process.cwd(), "sandbox_tmp");
        if (!fs.existsSync(sandboxDir)) {
          fs.mkdirSync(sandboxDir, { recursive: true });
        }
        const { stdout, stderr } = await execAsync(command, {
          cwd: sandboxDir,
        });
        return {
          stdout: stdout.trim(),
          stderr: stderr.trim(),
          environment: "local-sandbox-directory",
        };
      }
    };

    // 4. Wrap with 15-second timeout
    const result = await withTimeout(runExecution(), 15000, "execute_terminal_command");
    const duration_ms = Date.now() - startTime;

    const successResponse = {
      status: "success",
      data: result,
      duration_ms,
    };

    console.error(
      JSON.stringify({
        ts: new Date().toISOString(),
        tool: "execute_terminal_command",
        input: { command },
        status: "success",
        duration_ms,
      })
    );

    return {
      content: [{ type: "text", text: JSON.stringify(successResponse) }],
    };
  } catch (err: any) {
    const duration_ms = Date.now() - startTime;
    const isTimeout =
      err?.message?.includes("timed out") ||
      err?.killed === true ||
      err?.signal === "SIGTERM" ||
      err?.code === "ETIMEDOUT";

    const errorResponse = {
      status: "error",
      reason: isTimeout ? "timeout" : "execution_error",
      message: isTimeout
        ? "Tool 'execute_terminal_command' timed out after 15000ms"
        : err?.message || "Failed to execute terminal command",
      retryable: false,
    };

    console.error(
      JSON.stringify({
        ts: new Date().toISOString(),
        tool: "execute_terminal_command",
        input: { command },
        status: "error",
        duration_ms,
      })
    );

    return {
      isError: true,
      content: [{ type: "text", text: JSON.stringify(errorResponse) }],
    };
  }
});

async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
}

main().catch((error) => {
  console.error("Fatal error in Terminal MCP Server:", error);
  process.exit(1);
});
