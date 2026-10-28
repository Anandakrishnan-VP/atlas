# ADR-007: Embedded In-Process ChromaDB Semantic Memory Architecture

## Status
Accepted

## Context
Phase 6 requires persistent memory context across agent sessions using local vector storage. The architecture must satisfy several constraints:
1. Zero cloud dependency for memory indexing/storage.
2. Graceful initialization on clean installs without errors when querying empty collections.
3. Strict relevance filtering to prevent low-similarity memories from confusing LLM decision loops.
4. Resilience across full process terminations and system reboots.

## Options Considered
1. **Option A — Standalone Vector Server (Chroma / Qdrant Docker Daemon)**:
   - Run vector database as a separate container or local HTTP service.
   - *Drawback*: Requires active daemon background process or Docker engine running continuously; adds port management and socket connection failure modes.
2. **Option B — Embedded SQLite with In-Memory Python Vectors**:
   - Manually manage embeddings and numpy cosine calculations.
   - *Drawback*: Poor performance on larger context sizes; lacks native HNSW indexing.
3. **Option C — Native Embedded ChromaDB (`chromadb.PersistentClient`) via Python MCP Server**:
   - Leverage ChromaDB's local embedded client pointing directly at `data/memory_store`.
   - Embeds SQLite metadata + HNSW vector index directly inside the server process.

## Decision
Implemented **Option C (Embedded ChromaDB via Python MCP Server)**.

## Reasoning
- **Zero Daemon Overhead**: No Docker container or network port required; database files are stored locally in `data/memory_store`.
- **Strict Similarity Thresholding**: An explicit threshold of `0.55` cosine similarity (`1.0 - distance`) prunes irrelevant matches at the server boundary before the LLM sees them.
- **Empty Collection Resiliency**: Pre-query count checks (`collection.count() == 0`) guarantee safe returns (`{"results": []}`) on brand-new installs without raising client exceptions.
- **Cross-Session Durability**: SQLite + HNSW tables persist reliably on disk, verified across independent process lifecycles.

## Consequences
- Requires Python runtime with `chromadb` package installed.
- Data directory `data/` must be gitignored to prevent binary index tracking in source control.
