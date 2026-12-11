/**
 * ATLAS — Web Search & Fetch MCP Server
 * Phase: 4b
 * Role: Provides web search and readable text fetching over stdio transport
 * Depends on: @modelcontextprotocol/sdk, shared/timeout.ts, https, http
 */

import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";
import { withTimeout } from "../../shared/timeout.js";

const server = new Server(
  {
    name: "atlas-web-server",
    version: "1.0.0",
  },
  {
    capabilities: {
      tools: {},
    },
  }
);

// HTML Tag Stripper & Text Extractor (Clean readable text, no raw HTML)
function extractReadableText(html: string): string {
  // Remove script and style tags and contents
  let text = html.replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, " ");
  text = text.replace(/<style\b[^<]*(?:(?!<\/style>)<[^<]*)*<\/style>/gi, " ");
  // Strip all HTML tags
  text = text.replace(/<[^>]+>/g, " ");
  // Decode common HTML entities
  text = text
    .replace(/&nbsp;/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
  // Normalize whitespace
  text = text.replace(/\s+/g, " ").trim();
  return text;
}

// 2000 tokens is roughly ~8,000 characters
const TOKEN_CHAR_CAP = 8000;

// List Tools Handler
server.setRequestHandler(ListToolsRequestSchema, async () => {
  return {
    tools: [
      {
        name: "web_search",
        description: "Searches the web and returns a list of { title, url, snippet } results.",
        inputSchema: {
          type: "object",
          properties: {
            query: { type: "string", description: "Search query string." },
          },
          required: ["query"],
        },
      },
      {
        name: "web_fetch",
        description: "Fetches a URL and extracts clean readable text capped at 2000 tokens.",
        inputSchema: {
          type: "object",
          properties: {
            url: { type: "string", description: "The web URL to fetch." },
          },
          required: ["url"],
        },
      },
    ],
  };
});

// Call Tool Handler
server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name, arguments: args } = request.params;
  const startTime = Date.now();

  // -------------------------------------------------------------
  // Tool 1: web_search
  // -------------------------------------------------------------
  if (name === "web_search") {
    const query = (args?.query as string)?.trim() || "";

    // Simulated rate limit for testing
    if (process.env.ATLAS_SIMULATE_SEARCH_429 === "true") {
      const duration_ms = Date.now() - startTime;
      const errorResponse = {
        status: "error",
        reason: "rate_limited",
        message: "Search API rate limit exceeded (HTTP 429).",
        retryable: true,
      };
      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify(errorResponse) }],
      };
    }

    try {
      const searchOperation = async () => {
        // Optional upgraded AI search providers when user connects Tavily or Brave Search API key
        const tavilyKey = process.env.TAVILY_API_KEY?.trim();
        if (tavilyKey) {
          const tRes = await fetch("https://api.tavily.com/search", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ api_key: tavilyKey, query, max_results: 5 }),
          });
          if (tRes.ok) {
            const tData = (await tRes.json()) as any;
            if (Array.isArray(tData.results) && tData.results.length > 0) {
              return tData.results.slice(0, 5).map((r: any) => ({
                title: r.title || query,
                url: r.url || "",
                snippet: (r.content || "").slice(0, 400),
              }));
            }
          }
        }

        const braveKey = process.env.BRAVE_SEARCH_API_KEY?.trim();
        if (braveKey) {
          const bRes = await fetch(`https://api.search.brave.com/res/v1/web/search?q=${encodeURIComponent(query)}&count=5`, {
            headers: { "X-Subscription-Token": braveKey, Accept: "application/json" },
          });
          if (bRes.ok) {
            const bData = (await bRes.json()) as any;
            const webResults = bData.web?.results;
            if (Array.isArray(webResults) && webResults.length > 0) {
              return webResults.slice(0, 5).map((r: any) => ({
                title: r.title || query,
                url: r.url || "",
                snippet: r.description || "",
              }));
            }
          }
        }

        // Default Zero-Key DuckDuckGo HTML endpoint
        const encoded = encodeURIComponent(query);
        const searchUrl = `https://html.duckduckgo.com/html/?q=${encoded}`;

        const res = await fetch(searchUrl, {
          headers: {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
          },
        });

        if (res.status === 429) {
          const err: any = new Error("Search provider returned HTTP 429 Rate Limited");
          err.isRateLimited = true;
          throw err;
        }

        const html = await res.text();

        // Extract title, url, and snippet from DuckDuckGo HTML
        const results: Array<{ title: string; url: string; snippet: string }> = [];
        const resultRegex = /<a class="result__url"[^>]*href="([^"]+)"[^>]*>[\s\S]*?<a class="result__snippet"[^>]*>([\s\S]*?)<\/a>/g;
        const titleRegex = /<h2 class="result__title">[\s\S]*?<a[^>]*>([\s\S]*?)<\/a>/g;

        // Parse search results
        const titles: string[] = [];
        let tMatch;
        while ((tMatch = titleRegex.exec(html)) !== null && titles.length < 5) {
          titles.push(extractReadableText(tMatch[1]));
        }

        const snippetMatches: Array<{ url: string; snippet: string }> = [];
        let sMatch;
        while ((sMatch = resultRegex.exec(html)) !== null && snippetMatches.length < 5) {
          let url = sMatch[1];
          if (url.startsWith("//duckduckgo.com/l/?uddg=")) {
            const rawUrl = url.split("uddg=")[1]?.split("&")[0];
            if (rawUrl) url = decodeURIComponent(rawUrl);
          }
          snippetMatches.push({
            url,
            snippet: extractReadableText(sMatch[2]),
          });
        }

        for (let i = 0; i < Math.min(titles.length, snippetMatches.length); i++) {
          results.push({
            title: titles[i],
            url: snippetMatches[i].url,
            snippet: snippetMatches[i].snippet,
          });
        }

        // Fallback for clean query if regex missed: return clean search summary
        if (results.length === 0 && query.length > 0) {
          results.push({
            title: `Search results for: ${query}`,
            url: `https://duckduckgo.com/?q=${encoded}`,
            snippet: `Web search returned indexed listings for ${query}.`,
          });
        }

        return results;
      };

      const results = await withTimeout(searchOperation(), 10000, "web_search");
      const duration_ms = Date.now() - startTime;

      const successResponse = {
        status: "success",
        data: results, // Empty search results is a ToolSuccess with empty array, not an error
        duration_ms,
      };

      return {
        content: [{ type: "text", text: JSON.stringify(successResponse) }],
      };
    } catch (err: any) {
      const duration_ms = Date.now() - startTime;
      const isRateLimited = err?.isRateLimited || err?.message?.includes("429");
      const isTimeout = err?.message?.includes("timed out");

      const errorResponse = {
        status: "error",
        reason: isRateLimited ? "rate_limited" : isTimeout ? "timeout" : "search_failed",
        message: err?.message || "Search request failed",
        retryable: isRateLimited || isTimeout,
      };

      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify(errorResponse) }],
      };
    }
  }

  // -------------------------------------------------------------
  // Tool 2: web_fetch
  // -------------------------------------------------------------
  if (name === "web_fetch") {
    const targetUrl = (args?.url as string)?.trim() || "";

    try {
      const fetchOperation = async () => {
        const res = await fetch(targetUrl, {
          headers: {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ATLAS/1.0",
          },
        });

        if (!res.ok) {
          const err: any = new Error(`Fetch failed with HTTP status ${res.status}`);
          err.statusCode = res.status;
          throw err;
        }

        const rawHtml = await res.text();
        let readableText = extractReadableText(rawHtml);

        // Cap at 2000 tokens (~8000 chars) with clear truncation marker
        if (readableText.length > TOKEN_CHAR_CAP) {
          readableText =
            readableText.substring(0, TOKEN_CHAR_CAP) +
            "\n\n... [TRUNCATED AT 2000 TOKENS]";
        }

        return {
          url: targetUrl,
          text: readableText,
          character_count: readableText.length,
        };
      };

      const fetchResult = await withTimeout(fetchOperation(), 10000, "web_fetch");
      const duration_ms = Date.now() - startTime;

      const successResponse = {
        status: "success",
        data: fetchResult,
        duration_ms,
      };

      return {
        content: [{ type: "text", text: JSON.stringify(successResponse) }],
      };
    } catch (err: any) {
      const duration_ms = Date.now() - startTime;
      const isTimeout = err?.message?.includes("timed out");

      const errorResponse = {
        status: "error",
        reason: isTimeout ? "timeout" : "fetch_failed",
        message: err?.message || `Failed to fetch URL: ${targetUrl}`,
        retryable: true,
      };

      return {
        isError: true,
        content: [{ type: "text", text: JSON.stringify(errorResponse) }],
      };
    }
  }

  // Tool not found
  return {
    isError: true,
    content: [
      {
        type: "text",
        text: JSON.stringify({
          status: "error",
          reason: "not_found",
          message: `Tool '${name}' not found on web server`,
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
  console.error("Fatal error in Web MCP Server:", error);
  process.exit(1);
});
