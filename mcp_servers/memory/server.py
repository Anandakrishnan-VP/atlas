"""
ATLAS — Semantic Memory MCP Server (Python Embedded ChromaDB)
Phase: 6
Role: Local persistent vector store using embedded ChromaDB.
Tools: store_memory, query_memory with strict similarity threshold filtering.
"""

import json
import os
import sys
import uuid
from pathlib import Path
import chromadb

# Ensure data directory exists
DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent.parent / "data" / "memory_store"
DB_PATH = Path(os.environ.get("ATLAS_MEMORY_PATH", str(DEFAULT_DB_PATH)))
DB_PATH.mkdir(parents=True, exist_ok=True)

# Similarity threshold for cosine distance (distance = 1 - similarity)
# Any query with similarity < 0.55 (distance > 0.45) is excluded from results.
SIMILARITY_THRESHOLD = 0.55

# Initialize persistent ChromaDB client
client = chromadb.PersistentClient(path=str(DB_PATH))
collection = client.get_or_create_collection(
    name="atlas_memory",
    metadata={"hnsw:space": "cosine"}
)


def handle_store_memory(text: str, metadata: dict = None) -> dict:
    if not text or not text.strip():
        return {
            "status": "error",
            "reason": "invalid_input",
            "message": "Memory text cannot be empty.",
            "retryable": False
        }

    clean_meta = metadata if isinstance(metadata, dict) else {}
    # Ensure all metadata values are primitive types supported by ChromaDB
    sanitized_meta = {k: str(v) if not isinstance(v, (str, int, float, bool)) else v for k, v in clean_meta.items()}
    if not sanitized_meta:
        sanitized_meta = {"source": "atlas_agent"}

    memory_id = f"mem_{uuid.uuid4().hex[:12]}"
    collection.add(
        documents=[text.strip()],
        metadatas=[sanitized_meta],
        ids=[memory_id]
    )

    return {
        "status": "success",
        "data": {
            "memory_id": memory_id,
            "text": text.strip(),
            "status": "stored"
        }
    }


def handle_query_memory(text: str, top_k: int = 3) -> dict:
    if not text or not text.strip():
        return {
            "status": "error",
            "reason": "invalid_input",
            "message": "Query text cannot be empty.",
            "retryable": False
        }

    # Clean handling for fresh/empty collection (zero memories)
    total_count = collection.count()
    if total_count == 0:
        return {
            "status": "success",
            "data": {
                "results": [],
                "count": 0,
                "threshold": SIMILARITY_THRESHOLD
            }
        }

    k = max(1, min(int(top_k or 3), total_count))
    query_res = collection.query(
        query_texts=[text.strip()],
        n_results=k,
        include=["documents", "metadatas", "distances"]
    )

    documents = query_res.get("documents", [[]])[0]
    metadatas = query_res.get("metadatas", [[]])[0]
    distances = query_res.get("distances", [[]])[0]

    filtered_results = []
    for doc, meta, dist in zip(documents, metadatas, distances):
        # In cosine distance space: distance = 1 - cosine_similarity
        similarity_score = round(1.0 - dist, 4)
        if similarity_score >= SIMILARITY_THRESHOLD:
            filtered_results.append({
                "text": doc,
                "metadata": meta,
                "score": similarity_score
            })

    return {
        "status": "success",
        "data": {
            "results": filtered_results,
            "count": len(filtered_results),
            "threshold": SIMILARITY_THRESHOLD
        }
    }


def main():
    """Runs standard stdio JSON-RPC MCP loop."""
    sys.stderr.write(f"[MEMORY]: ChromaDB persistent server active at: {DB_PATH}\n")
    sys.stderr.flush()

    while True:
        line = sys.stdin.readline()
        if not line:
            break
        line_str = line.strip()
        if not line_str:
            continue

        try:
            req = json.loads(line_str)
        except json.JSONDecodeError:
            continue

        req_id = req.get("id")
        method = req.get("method")

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "atlas-memory-server", "version": "1.0.0"}
                }
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()

        elif method == "notifications/initialized":
            continue

        elif method == "tools/list":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "store_memory",
                            "description": "Stores a text memory with optional metadata into local persistent vector store.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "text": {"type": "string", "description": "Text to persist in memory."},
                                    "metadata": {"type": "object", "description": "Arbitrary key-value metadata."}
                                },
                                "required": ["text"]
                            }
                        },
                        {
                            "name": "query_memory",
                            "description": "Queries semantic memory by similarity. Filters out results below similarity threshold.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "text": {"type": "string", "description": "Query text to search for in memory."},
                                    "top_k": {"type": "number", "description": "Maximum number of results (default: 3)."}
                                },
                                "required": ["text"]
                            }
                        }
                    ]
                }
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()

        elif method == "tools/call":
            params = req.get("params", {})
            tool_name = params.get("name")
            args = params.get("arguments", {})

            if tool_name == "store_memory":
                res = handle_store_memory(args.get("text", ""), args.get("metadata", {}))
            elif tool_name == "query_memory":
                res = handle_query_memory(args.get("text", ""), args.get("top_k", 3))
            else:
                res = {
                    "status": "error",
                    "reason": "not_found",
                    "message": f"Tool '{tool_name}' not found on memory server.",
                    "retryable": False
                }

            is_error = res.get("status") == "error"
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res)}],
                    "isError": is_error
                }
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
