/**
 * ATLAS — Browser Automation MCP Server
 * Phase: 4c
 * Role: Provides browser automation (YouTube search & playback) using persistent Playwright context
 * Depends on: playwright, @modelcontextprotocol/sdk, shared/timeout.ts
 */

import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";
import { Browser, BrowserContext, chromium } from "playwright";
import { withTimeout } from "../../shared/timeout.js";

// Module-level persistent browser state (launched once at startup)
let browserInstance: Browser | null = null;
let browserContext: BrowserContext | null = null;

async function getBrowserContext(): Promise<BrowserContext> {
  if (!browserInstance) {
    browserInstance = await chromium.launch({
      headless: true,
      args: [
        "--no-sandbox",
        "--disable-setuid-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
      ],
    });
    browserContext = await browserInstance.newContext({
      userAgent:
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
      viewport: { width: 1280, height: 720 },
    });
    console.error("[BROWSER]: Launched persistent Chromium browser instance.");
  }
  return browserContext!;
}

const server = new Server(
  {
    name: "atlas-browser-server",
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
        name: "search_and_play_video",
        description: "Searches YouTube and navigates to play the requested video.",
        inputSchema: {
          type: "object",
          properties: {
            query: { type: "string", description: "Search query for the video to play." },
          },
          required: ["query"],
        },
      },
    ],
  };
});

// Call Tool Handler
server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name, arguments: args } = request.params;
  const startTime = Date.now();

  if (name !== "search_and_play_video") {
    const errorResponse = {
      status: "error",
      reason: "not_found",
      message: `Tool '${name}' not found on browser server`,
      retryable: false,
    };
    return {
      isError: true,
      content: [{ type: "text", text: JSON.stringify(errorResponse) }],
    };
  }

  const query = (args?.query as string)?.trim() || "";

  try {
    const playOperation = async () => {
      const context = await getBrowserContext();
      const page = await context.newPage();

      try {
        const searchUrl = `https://www.youtube.com/results?search_query=${encodeURIComponent(query)}`;
        await page.goto(searchUrl, { waitUntil: "commit", timeout: 15000 });

        const simulateMismatch = process.env.ATLAS_SIMULATE_SELECTOR_MISMATCH === "true";
        const selector = simulateMismatch
          ? "nonexistent-layout-selector"
          : "ytd-video-renderer a#video-title, #video-title";

        let videoElement;
        try {
          videoElement = await page.waitForSelector(selector, { timeout: simulateMismatch ? 2000 : 8000 });
        } catch {
          const err: any = new Error(`Video listing selector '${selector}' not found on page`);
          err.reason = "selector_not_found";
          throw err;
        }

        const videoTitle = (await videoElement.innerText()) || query;
        const videoHref = await videoElement.getAttribute("href");
        const fullUrl = videoHref ? `https://www.youtube.com${videoHref}` : page.url();

        // Navigate to watch page
        await videoElement.click();
        await page.waitForTimeout(1000); // Allow player initialization

        return {
          title: videoTitle.trim(),
          url: fullUrl,
          status: "playing",
        };
      } finally {
        await page.close();
      }
    };

    const result = await withTimeout(playOperation(), 15000, "search_and_play_video");
    const duration_ms = Date.now() - startTime;

    const successResponse = {
      status: "success",
      data: result,
      duration_ms,
    };

    return {
      content: [{ type: "text", text: JSON.stringify(successResponse) }],
    };
  } catch (err: any) {
    const duration_ms = Date.now() - startTime;
    const isSelectorNotFound = err?.reason === "selector_not_found" || err?.message?.includes("selector");
    const isTimeout = err?.message?.includes("timed out");

    const errorResponse = {
      status: "error",
      reason: isSelectorNotFound ? "selector_not_found" : isTimeout ? "timeout" : "browser_error",
      message: err?.message || "Failed to automate browser playback",
      retryable: isSelectorNotFound ? false : isTimeout,
    };

    return {
      isError: true,
      content: [{ type: "text", text: JSON.stringify(errorResponse) }],
    };
  }
});

async function main() {
  // Pre-warm browser context before accepting requests
  await getBrowserContext();

  const transport = new StdioServerTransport();
  await server.connect(transport);
}

// Clean shutdown handler
process.on("SIGINT", async () => {
  if (browserInstance) await browserInstance.close();
  process.exit(0);
});

process.on("SIGTERM", async () => {
  if (browserInstance) await browserInstance.close();
  process.exit(0);
});

main().catch((error) => {
  console.error("Fatal error in Browser MCP Server:", error);
  process.exit(1);
});
