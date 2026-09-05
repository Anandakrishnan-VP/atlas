/**
 * ATLAS — Timeout Wrapper Utility
 * Phase: 1
 * Role: Provides reusable generic promise timeout wrapper across all MCP tool servers
 * Depends on: none
 */

export async function withTimeout<T>(
  promise: Promise<T>,
  ms: number,
  toolName: string
): Promise<T> {
  const timeout = new Promise<never>((_, reject) =>
    setTimeout(() => reject(new Error(`Tool '${toolName}' timed out after ${ms}ms`)), ms)
  );
  return Promise.race([promise, timeout]);
}
