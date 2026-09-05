# 07 — Experiments & Benchmarks Log

## 1. Experiment Registry

This file records all experimental evaluations, router accuracy benchmarks, latency measurements, and failure recovery tests.

| Experiment ID | Date | Objective | Status | Result Summary |
|---|---|---|---|---|
| **EXP-000** | 2026-09-05 | Scaffold verification & documentation structure initialization | `COMPLETED` | Initialized dual-layer academic & engineering docs. |
| **EXP-P0-01** | *Pending* | Keyring auth token roundtrip & OAuth callback auto-shutdown | `PLANNED` | Pending Phase 0 implementation. |
| **EXP-P1-01** | *Pending* | MCP JSON-RPC over stdio system metrics latency benchmark | `PLANNED` | Pending Phase 1 implementation. |
| **EXP-P2-01** | *Pending* | Fast-path router classification accuracy vs latency | `PLANNED` | Pending Phase 2 implementation. |
| **EXP-P3-01** | *Pending* | Confirmation gate non-bypassability test under fast & slow path | `PLANNED` | Pending Phase 3 implementation. |

---

## 2. Standard Experiment Format

Future experiments must strictly adhere to the following record structure:

```markdown
# Experiment EXP-XXX

Date: YYYY-MM-DD
Objective:
Hypothesis:

## Dataset
Name:
Version:
Samples:
Split:
Preprocessing:

## Configuration
Model / Orchestrator:
Architecture:
Hyperparameters:
Hardware:
Software environment:
Random seed:

## Metrics
Metric definitions:
Target metric:

## Results
| Metric | Previous Best | Current | Change |
|---|---:|---:|---:|

## Observations
Detailed analysis of results.

## Conclusion
What was learned.

## Decision
Adopt / Reject / Investigate Further

## Next Experiment
Next test step.
```
