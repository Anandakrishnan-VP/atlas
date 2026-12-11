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

function refreshGoogleToken(): { access_token?: string; refresh_token?: string } | null {
  try {
    const pythonCmd = process.platform === "win32" ? "python" : "python3";
    const stdout = execFileSync(
      pythonCmd,
      [
        "-c",
        "from orchestrator.auth.gmail_auth import refresh_google_token; import json; t = refresh_google_token(); print(json.dumps(t) if t else 'null')",
      ],
      { encoding: "utf-8", timeout: 8000 }
    );
    return JSON.parse(stdout.trim());
  } catch {
    return null;
  }
}

async function googleFetchWithRefresh(url: string, init: RequestInit = {}): Promise<Response> {
  const token = getStoredGmailToken();
  if (!token || !token.access_token) {
    const err: any = new Error("Gmail authorization missing. Please connect your Gmail account from Settings.");
    err.reason = "auth_expired";
    throw err;
  }

  const doReq = (accessToken: string) =>
    fetch(url, {
      ...init,
      headers: {
        ...(init.headers || {}),
        Authorization: `Bearer ${accessToken}`,
      },
    });

  let resp = await doReq(token.access_token);
  if (resp.status === 401 && token.refresh_token) {
    const refreshed = refreshGoogleToken();
    if (refreshed?.access_token) {
      resp = await doReq(refreshed.access_token);
    }
  }
  return resp;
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
      {
        name: "list_emails",
        description: "Lists recent or unread emails from Gmail inbox matching an optional Gmail search query.",
        inputSchema: {
          type: "object",
          properties: {
            query: { type: "string", description: "Gmail query (e.g. 'is:unread', 'from:boss@company.com')." },
            max_results: { type: "number", description: "Max emails to list (default 5, max 15)." },
          },
        },
      },
      {
        name: "read_email",
        description: "Reads the subject, sender, and body text of a specific email message by message_id.",
        inputSchema: {
          type: "object",
          properties: {
            message_id: { type: "string", description: "Gmail message ID returned by list_emails." },
          },
          required: ["message_id"],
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

        const rawMessage = encodeRFC2822Message(to, subject, body);
        const resp = await googleFetchWithRefresh("https://gmail.googleapis.com/gmail/v1/users/me/drafts", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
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

        const resp = await googleFetchWithRefresh("https://gmail.googleapis.com/gmail/v1/users/me/drafts/send", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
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

  // 3. LIST EMAILS TOOL (read_only)
  if (name === "list_emails") {
    const query = (args?.query as string)?.trim() || "in:inbox";
    const maxResults = Math.min(15, Math.max(1, Number(args?.max_results || 5)));

    try {
      const listOperation = async () => {
        if (process.env.ATLAS_SIMULATE_GMAIL === "true") {
          return {
            query,
            messages: [
              { id: "msg_sim_1", from: "advisor@university.edu", subject: "Capstone Review Schedule", snippet: "Please share your updated ATLAS architecture demo link before Friday." },
              { id: "msg_sim_2", from: "github@noreply.github.com", subject: "[atlas] Workflow check completed", snippet: "All automated checks passed on branch main." },
            ],
          };
        }

        const listUrl = `https://gmail.googleapis.com/gmail/v1/users/me/messages?q=${encodeURIComponent(query)}&maxResults=${maxResults}`;
        const listResp = await googleFetchWithRefresh(listUrl);
        if (listResp.status === 401 || listResp.status === 403) {
          const err: any = new Error("Gmail authorization expired or missing read scope. Reconnect Gmail in Settings.");
          err.reason = "auth_expired";
          throw err;
        }
        if (!listResp.ok) {
          throw new Error(`Gmail list failed (HTTP ${listResp.status})`);
        }
        const listData = (await listResp.json()) as any;
        const rawIds: Array<{ id: string }> = listData.messages || [];

        const messages = [];
        for (const item of rawIds.slice(0, maxResults)) {
          const msgResp = await googleFetchWithRefresh(
            `https://gmail.googleapis.com/gmail/v1/users/me/messages/${item.id}?format=metadata&metadataHeaders=From&metadataHeaders=Subject&metadataHeaders=Date`
          );
          if (msgResp.ok) {
            const msgJson = (await msgResp.json()) as any;
            const headers: Array<{ name: string; value: string }> = msgJson.payload?.headers || [];
            const headerMap: Record<string, string> = {};
            for (const h of headers) headerMap[h.name.toLowerCase()] = h.value;
            messages.push({
              id: msgJson.id,
              from: headerMap["from"] || "Unknown",
              subject: headerMap["subject"] || "(No Subject)",
              date: headerMap["date"] || "",
              snippet: msgJson.snippet || "",
            });
          }
        }
        return { query, count: messages.length, messages };
      };

      const result = await withTimeout(listOperation(), 10000, "list_emails");
      return {
        content: [{ type: "text", text: JSON.stringify({ status: "success", data: result, duration_ms: Date.now() - startTime }) }],
      };
    } catch (err: any) {
      const isAuth = err?.reason === "auth_expired";
      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify({ status: "error", reason: isAuth ? "auth_expired" : "list_failed", message: err?.message || "Failed to list emails", retryable: !isAuth }) }],
      };
    }
  }

  // 4. READ EMAIL TOOL (read_only)
  if (name === "read_email") {
    const messageId = (args?.message_id as string)?.trim() || "";
    if (!messageId) {
      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify({ status: "error", reason: "invalid_input", message: "Missing message_id.", retryable: false }) }],
      };
    }
    try {
      const readOp = async () => {
        if (process.env.ATLAS_SIMULATE_GMAIL === "true") {
          return { id: messageId, from: "advisor@university.edu", subject: "Capstone Review Schedule", body: "Please share your updated ATLAS architecture demo link before Friday." };
        }
        const resp = await googleFetchWithRefresh(`https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(messageId)}?format=full`);
        if (resp.status === 401 || resp.status === 403) {
          const err: any = new Error("Gmail authorization expired. Reconnect Gmail in Settings.");
          err.reason = "auth_expired";
          throw err;
        }
        if (!resp.ok) throw new Error(`Gmail read failed (HTTP ${resp.status})`);
        const msgJson = (await resp.json()) as any;
        const headers: Array<{ name: string; value: string }> = msgJson.payload?.headers || [];
        const headerMap: Record<string, string> = {};
        for (const h of headers) headerMap[h.name.toLowerCase()] = h.value;

        let bodyText = msgJson.snippet || "";
        const decodeB64 = (d: string) => Buffer.from(d.replace(/-/g, "+").replace(/_/g, "/"), "base64").toString("utf-8");
        if (msgJson.payload?.body?.data) {
          bodyText = decodeB64(msgJson.payload.body.data);
        } else if (Array.isArray(msgJson.payload?.parts)) {
          const plainPart = msgJson.payload.parts.find((p: any) => p.mimeType === "text/plain" && p.body?.data);
          if (plainPart) bodyText = decodeB64(plainPart.body.data);
        }
        return {
          id: msgJson.id,
          from: headerMap["from"] || "Unknown",
          to: headerMap["to"] || "",
          subject: headerMap["subject"] || "(No Subject)",
          date: headerMap["date"] || "",
          body: bodyText.slice(0, 4000),
        };
      };
      const result = await withTimeout(readOp(), 10000, "read_email");
      return {
        content: [{ type: "text", text: JSON.stringify({ status: "success", data: result, duration_ms: Date.now() - startTime }) }],
      };
    } catch (err: any) {
      const isAuth = err?.reason === "auth_expired";
      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify({ status: "error", reason: isAuth ? "auth_expired" : "read_failed", message: err?.message || "Failed to read email", retryable: !isAuth }) }],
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
