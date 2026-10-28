/**
 * ATLAS — Gmail Integration MCP Server
 * Phase: 5
 * Role: Provides draft_email and send_email tools with strict structural separation
 * Depends on: @modelcontextprotocol/sdk, shared/timeout.ts, orchestrator/auth/token_store.py
 */

import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";
import { execFileSync } from "child_process";
import { withTimeout } from "../../shared/timeout.js";

const server = new Server(
  {
    name: "atlas-gmail-server",
    version: "1.0.0",
  },
  {
    capabilities: {
      tools: {},
    },
  }
);

// Email address pre-flight regex
const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/**
 * Retrieves the stored Gmail OAuth token from the native OS keyring
 * using orchestrator/auth/token_store.py.
 */
function getStoredGmailToken(): { access_token?: string; refresh_token?: string } | null {
  try {
    const pythonCmd = process.platform === "win32" ? "python" : "python3";
    const stdout = execFileSync(
      pythonCmd,
      [
        "-c",
        "from orchestrator.auth.token_store import get_token; import json; t = get_token('gmail'); print(json.dumps(t) if t else 'null')",
      ],
      { encoding: "utf-8", timeout: 4000 }
    );
    const parsed = JSON.parse(stdout.trim());
    return parsed;
  } catch (err: any) {
    console.error("[GMAIL]: Error fetching token from keyring:", err?.message || err);
    return null;
  }
}

/**
 * Formats an RFC 2822 email message and base64url-encodes it.
 */
function encodeRFC2822Message(to: string, subject: string, body: string): string {
  const lines = [
    `To: ${to}`,
    `Subject: =?UTF-8?B?${Buffer.from(subject, "utf-8").toString("base64")}?=`,
    "MIME-Version: 1.0",
    "Content-Type: text/plain; charset=UTF-8",
    "Content-Transfer-Encoding: 8bit",
    "",
    body,
  ];
  const rfc2822String = lines.join("\r\n");
  return Buffer.from(rfc2822String, "utf-8")
    .toString("base64")
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

// List Tools Handler
server.setRequestHandler(ListToolsRequestSchema, async () => {
  return {
    tools: [
      {
        name: "draft_email",
        description: "Creates an email draft in Gmail. Returns the draft ID for user review before sending.",
        inputSchema: {
          type: "object",
          properties: {
            to: { type: "string", description: "Recipient email address." },
            subject: { type: "string", description: "Subject line of the email." },
            body: { type: "string", description: "Body text of the email." },
          },
          required: ["to", "subject", "body"],
        },
      },
      {
        name: "send_email",
        description: "Sends an existing Gmail draft by draft_id. Structurally requires a valid draft_id.",
        inputSchema: {
          type: "object",
          properties: {
            draft_id: { type: "string", description: "Unique identifier of the existing draft to send." },
          },
          required: ["draft_id"],
        },
      },
    ],
  };
});

// Call Tool Handler
server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name, arguments: args } = request.params;
  const startTime = Date.now();

  // 1. DRAFT EMAIL TOOL
  if (name === "draft_email") {
    const to = (args?.to as string)?.trim() || "";
    const subject = (args?.subject as string)?.trim() || "";
    const body = (args?.body as string) || "";

    // Pre-flight recipient validation
    if (!EMAIL_REGEX.test(to)) {
      const errorResponse = {
        status: "error",
        reason: "invalid_input",
        message: `Invalid recipient email address format: '${to}'. Please provide a valid email (e.g. user@example.com).`,
        retryable: false,
      };
      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify(errorResponse) }],
      };
    }

    try {
      const draftOperation = async () => {
        // Simulation hooks for automated testing
        if (process.env.ATLAS_SIMULATE_GMAIL_EXPIRED === "true") {
          const err: any = new Error("OAuth token expired or revoked");
          err.reason = "auth_expired";
          throw err;
        }

        if (process.env.ATLAS_SIMULATE_GMAIL === "true") {
          return {
            draft_id: `draft_sim_${Date.now()}`,
            to,
            subject,
            body_preview: body.slice(0, 150),
            status: "draft_created",
          };
        }

        const token = getStoredGmailToken();
        if (!token || !token.access_token) {
          const err: any = new Error("Gmail authorization missing. Please connect your Gmail account from Settings.");
          err.reason = "auth_expired";
          throw err;
        }

        const rawMessage = encodeRFC2822Message(to, subject, body);
        const resp = await fetch("https://gmail.googleapis.com/gmail/v1/users/me/drafts", {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token.access_token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            message: {
              raw: rawMessage,
            },
          }),
        });

        if (resp.status === 401 || resp.status === 403) {
          const err: any = new Error("Gmail authorization expired or revoked. Please reconnect your account from Settings.");
          err.reason = "auth_expired";
          throw err;
        }

        if (!resp.ok) {
          const errText = await resp.text();
          throw new Error(`Gmail API draft creation failed (HTTP ${resp.status}): ${errText}`);
        }

        const data = (await resp.json()) as any;
        return {
          draft_id: data.id,
          to,
          subject,
          body_preview: body.slice(0, 150),
          status: "draft_created",
        };
      };

      const result = await withTimeout(draftOperation(), 10000, "draft_email");
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify({
              status: "success",
              data: result,
              duration_ms: Date.now() - startTime,
            }),
          },
        ],
      };
    } catch (err: any) {
      const isAuthExpired = err?.reason === "auth_expired" || err?.message?.includes("expired") || err?.message?.includes("revoked");
      const isTimeout = err?.message?.includes("timed out");

      return {
        isError: true,
        content: [
          {
            type: "text",
            text: JSON.stringify({
              status: "error",
              reason: isAuthExpired ? "auth_expired" : isTimeout ? "timeout" : err?.reason || "draft_failed",
              message: err?.message || "Failed to create email draft",
              retryable: isAuthExpired ? false : isTimeout,
            }),
          },
        ],
      };
    }
  }

  // 2. SEND EMAIL TOOL (STRUCTURALLY RESTRICTED TO draft_id ONLY)
  if (name === "send_email") {
    // Structural boundary enforcement: reject inline composition attempts
    if (args && (args.to || args.subject || args.body)) {
      const errorResponse = {
        status: "error",
        reason: "invalid_input",
        message: "Structural violation: 'send_email' accepts ONLY 'draft_id'. Emails must be composed via 'draft_email' first.",
        retryable: false,
      };
      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify(errorResponse) }],
      };
    }

    const draftId = (args?.draft_id as string)?.trim() || "";
    if (!draftId) {
      const errorResponse = {
        status: "error",
        reason: "invalid_input",
        message: "Missing required parameter 'draft_id'.",
        retryable: false,
      };
      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify(errorResponse) }],
      };
    }

    try {
      const sendOperation = async () => {
        // Simulation hooks for automated testing
        if (process.env.ATLAS_SIMULATE_GMAIL_EXPIRED === "true") {
          const err: any = new Error("OAuth token expired or revoked");
          err.reason = "auth_expired";
          throw err;
        }

        if (process.env.ATLAS_SIMULATE_GMAIL === "true") {
          return {
            message_id: `msg_sim_${Date.now()}`,
            draft_id: draftId,
            status: "sent",
          };
        }

        const token = getStoredGmailToken();
        if (!token || !token.access_token) {
          const err: any = new Error("Gmail authorization missing. Please connect your Gmail account from Settings.");
          err.reason = "auth_expired";
          throw err;
        }

        const resp = await fetch("https://gmail.googleapis.com/gmail/v1/users/me/drafts/send", {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token.access_token}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            id: draftId,
          }),
        });

        if (resp.status === 401 || resp.status === 403) {
          const err: any = new Error("Gmail authorization expired or revoked. Please reconnect your account from Settings.");
          err.reason = "auth_expired";
          throw err;
        }

        if (!resp.ok) {
          const errText = await resp.text();
          throw new Error(`Gmail API send draft failed (HTTP ${resp.status}): ${errText}`);
        }

        const data = (await resp.json()) as any;
        return {
          message_id: data.id,
          draft_id: draftId,
          status: "sent",
        };
      };

      const result = await withTimeout(sendOperation(), 10000, "send_email");
      return {
        content: [
          {
            type: "text",
            text: JSON.stringify({
              status: "success",
              data: result,
              duration_ms: Date.now() - startTime,
            }),
          },
        ],
      };
    } catch (err: any) {
      const isAuthExpired = err?.reason === "auth_expired" || err?.message?.includes("expired") || err?.message?.includes("revoked");
      const isTimeout = err?.message?.includes("timed out");

      return {
        isError: true,
        content: [
          {
            type: "text",
            text: JSON.stringify({
              status: "error",
              reason: isAuthExpired ? "auth_expired" : isTimeout ? "timeout" : err?.reason || "send_failed",
              message: err?.message || "Failed to send email draft",
              retryable: isAuthExpired ? false : isTimeout,
            }),
          },
        ],
      };
    }
  }

  // Unknown tool
  return {
    isError: true,
    content: [
      {
        type: "text",
        text: JSON.stringify({
          status: "error",
          reason: "not_found",
          message: `Tool '${name}' not found on gmail server`,
          retryable: false,
        }),
      },
    ],
  };
});

async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
}

main().catch((error) => {
  console.error("Fatal error in Gmail MCP Server:", error);
  process.exit(1);
});
