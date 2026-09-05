# 05 — Dataset Specifications

## 1. Overview

ATLAS is primarily a real-time agentic tool orchestration framework rather than a supervised model trained from a custom tabular/image dataset.

However, dataset management applies to two specific components of the system:
1. **Routing Benchmark Dataset** (used to evaluate fast-path classification accuracy in Phase 2).
2. **Vector Memory Embeddings Store** (used for long-term agent memory retrieval in Phase 6).

---

## 2. Fast-Path Router Evaluation Dataset (`PLANNED / PHASE 2`)

- **Name**: `atlas_router_benchmark_v1`
- **Objective**: Evaluate query routing accuracy between `simple` (direct execution) and `complex` (multi-step planning).
- **Target Samples**: 200 synthetic and annotated user queries.
- **Class Distribution**:
  - `simple`: 100 queries (e.g., "Check CPU temperature", "What time is it?", "Get free memory").
  - `complex`: 100 queries (e.g., "Find the latest quarterly report, summarize it, and draft an email to boss@company.com").
- **Train/Val/Test Split**: 0 / 0 / 200 (Evaluation benchmark set only).
- **Known Bias**: Focused on developer automation and system management tasks.

---

## 3. Vector Memory Store Dataset (`PLANNED / PHASE 6`)

- **Name**: Local Vector Store Index (`chromadb` / `faiss`)
- **Source**: Dynamic user conversation history and tool execution logs.
- **Preprocessing**: Text chunking (chunk size: 512 tokens, overlap: 64 tokens), embedding via standard dense embeddings model.
- **Privacy & License**: Local storage on user machine; 0 external telemetry.
