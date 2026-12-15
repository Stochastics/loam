# Loam Roadmap

## Core Philosophy: Infinitely Flexible, Zero Bloat
Keep the core harness lean, transparent, and hackable — pushing extensibility to **plain YAML workflows, `.loam/tools/*.py` plugins, `.loam/skills/*.md`, and stdio MCP servers** instead of heavy framework abstractions.

## Core Harness & Innovations
- [x] **Logs (`loam logs`)** — CLI audit timeline with tokens, latency, USD cost, and receipt status.
- [x] **Smart Git-Native Memory (`loam memory status/add/prune/compact/reflect`)** — `.loam/memory.md` with TTL, provenance tags, **Memory Entropy `H(M)`**, BM25 Top-K retrieval, and human-gated post-run lessons.
- [x] **Pluggable Skills (`skills:` + `loam skills` + `loam setup`)** — drop-in markdown playbooks.
- [x] **Complete Auditability (`loam/audit.py` + `receipt.json` + `loam verify`)** — tamper-evident SHA-256 hashes of inputs, outputs, and full `trace.jsonl`.
- [x] **Declarative Evals (`loam eval` + `evals/`)** — YAML eval suites with 8 deterministic/rubric graders for single- vs. cross-model benchmarking.
- [x] **Stage Resuming (`--resume`, `--from`) & Multi-Model Racing (`loam replay`)** — checkpointed recovery and isolated A/B model races from any stage.
- [x] **Human Checkpoints (`type: checkpoint`) & Custom Tool Plugins (`.loam/tools/*.py`)** — pause mid-run for sign-off and plug in PDF/Excel/DOCX tools without forking Loam.
- [x] **Zero-Dependency Stdio MCP Client (`loam/mcp.py`)** — JSON-RPC 2.0 over stdio with configurable per-request timeouts.

## Up Next (Launch Prep)
- [ ] **Live Benchmark Run** — run `loam eval evals/adversarial_security.yaml` live (single-vendor vs. two-vendor) and publish real numbers in `README.md`.
- [ ] **Read-Only SQL MCP Starter Guide** — copy-paste `SELECT`-only safety rails for SQLite / Postgres / DuckDB.
- [ ] **Release Polish** — MIT `LICENSE`, 15-second terminal GIF, PyPI publish, and Giant Annotated Code & Theory Walkthrough Book.
- [ ] **Companion Repo (`loam-cookbook`)** — dedicated repo of complex real-world playbooks while keeping core `loam` tiny.
