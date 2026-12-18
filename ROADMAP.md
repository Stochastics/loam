# Loam — Architecture & Roadmap

## Core Philosophy: Infinitely Flexible, Zero Bloat
Keep the core harness lean, transparent, and hackable — pushing extensibility to **plain YAML workflows, `.loam/tools/*.py` plugins, `.loam/skills/*.md`, and stdio MCP servers** instead of heavy framework abstractions.

---

## 1. Architecture Inventory (25 Unit Tests Passing)

| Module | What It Does | Key Strength |
| :--- | :--- | :--- |
| `loam/harness.py` | LiteLLM tool loop, streaming, auto-retry shield (`stream → sync`), crash rollback, per-call token/latency/USD cost telemetry | Model-agnostic (Ollama, OpenRouter, Anthropic, OpenAI, Gemini) with rollback & live usage tracking |
| `loam/tools.py` | Sandboxed file/shell tools, unified diffs, read-only `spawn_subagent`, `.loam/tools/*.py` plugin loader | Strict workspace sandboxing, non-recursive subagents, zero-fork custom tool plugins (PDF/Excel/DOCX) |
| `loam/config.py` | YAML workflow compiler (`agents:`, `stages:`, `memory:`, `skills:`, `mcp_servers:`), `.loam/*.yaml` overrides, user config | Plain YAML crews — zero hard-coded Python per workflow |
| `loam/engine.py` | 5-stage orchestrator (`single`, `debate`, `gate`, `parallel_review`, `checkpoint`) + atomic `state.json` per-stage `--resume` / `--from` | Cross-model adversarial review, gate-failure fix loops, human checkpoints, and crash-safe resuming |
| `loam/audit.py` | `TraceLogger` (`trace.jsonl`), SHA-256 helpers, canonical `receipt.json` self-hashing, and `verify_receipt()` | Tamper-evident auditability (`loam verify`) for regulated/enterprise workflows |
| `loam/validators.py` | Deterministic gates (`shell`, `files_exist`, `html_js` via `node --check` with exact line mapping), CSV profiler, `model.json` inline injector, git diff capture | Hard non-LLM verification wired directly into the loop |
| `loam/memory.py` | Git-native `.loam/memory.md` with TTL, provenance (`human`/`inferred`), tags, **Memory Entropy `H(M)`**, BM25 Top-K retrieval, `prune`, LLM `compact`, and human-gated `reflect` | Solves forgetting, token bloat, and memory poisoning without a black-box vector DB |
| `loam/skills.py` | Pluggable Markdown playbooks (`.loam/skills/*.md` & `~/.config/loam/skills/*.md`) | Reusable domain rules across workflows |
| `loam/mcp.py` | Zero-dependency stdio JSON-RPC 2.0 MCP client with per-request `timeout:` & clean process teardown | Connects Postgres, SQLite, Snowflake, Slack, GitHub via 3 lines of YAML |
| `loam/evals.py` | Declarative YAML eval runner (`loam eval` + `evals/`) with 8 deterministic/rubric graders | Hard scorecards comparing single-vendor vs. two-vendor bug-catch rates, tokens, and USD cost |
| `loam/replay.py` | Stage Replay & Multi-Model A/B Racing (`loam replay --from <stage> --models m1,m2,m3`) | Freezes earlier stages and races models on isolated clones with side-by-side gate/cost scorecards |
| `loam/cli.py` + `ui.py` | `loam` CLI (`list`, `init`, `setup`, `logs`, `verify`, `eval`, `replay`, `memory`, `skills`, `run`), `moss` REPL, colored diffs, spinner | Clean daily-driver UX |
| `loam/presets/*.yaml` | 8 built-in YAML crews (`moss`, `nightshade`, `aster`, `foxglove`, `sage`, `gorse`, `bramble`, `reed`) | Ready out of the box across coding, security, data, research, testing, migrations, and writing |

---

## 2. Roadmap & Remaining Checklist

### Completed Core Engine (Phases 1 & 2)
- [x] **Logs (`loam logs`)** — CLI audit timeline with tokens, latency, USD cost, and receipt verification
- [x] **Smart Git-Native Memory + Memory Entropy `H(M)`** (`loam memory status/add/prune/compact/reflect`, TTL, provenance, Top-K retrieval, tail-preserving cap)
- [x] **Pluggable Skills (`skills:` + `loam skills` + `loam setup`)** — drop-in markdown playbooks
- [x] **Zero-Dependency Stdio MCP Client (`loam/mcp.py`)** — JSON-RPC 2.0 with configurable per-request timeouts & clean teardown
- [x] **Stage Resuming (`--resume`, `--from`) & Multi-Model Racing (`loam replay`)** — checkpointed recovery and isolated A/B model races
- [x] **Complete Auditability (`loam/audit.py` + `receipt.json` + `loam verify`)** — tamper-evident SHA-256 hashes of inputs, outputs, and full `trace.jsonl`
- [x] **Declarative Eval Runner (`loam eval` + `evals/`)** — starter adversarial security & memory recall benchmarks
- [x] **Human-in-the-Loop Checkpoints (`type: checkpoint`) & Custom Tool Plugins (`.loam/tools/*.py`)**

### Remaining — Launch Prep (Phase 3)
- [ ] **Live Benchmark Run** — run `loam eval evals/adversarial_security.yaml` live (single-vendor vs. two-vendor) and publish real numbers in `README.md`
- [x] **Read-Only SQL MCP Starter Guide** — copy-paste `SELECT`-only safety rails for SQLite / Postgres / DuckDB (`docs/sql_mcp_guide.md`)
- [x] **Per-Agent `api_base:` Support** — mix local Mac Studio MLX/vLLM/Ollama servers with direct cloud APIs in the same YAML
- [x] **MIT `LICENSE`** (`LICENSE`)
- [ ] **Release Polish** — 15-second terminal GIF in `README.md`, PyPI publish, and optional 1995 retro touch on `docs/index.html`
- [ ] **Giant Annotated Code & Theory Walkthrough Book** (`docs/loam_engineering_book.md` + `.pdf`) — full line-by-line code + systems theory

### Companion Repo (Phase 4)
- [ ] **Launch `github.com/Stochastics/loam-cookbook`** — curated book of deep, real-world production playbooks (SQL Server / Postgres / Snowflake MCP, due diligence, compliance/document audit, SRE forensics, PR security gates)

---

## 3. Honest Caveats
- **Live real-model verification:** Unit tests (25 tests) mock LLMs; run the live `loam eval` benchmark before launch to publish verified numbers.
- **Shell command sandboxing under `-y`:** `write_file`/`edit_file` enforce strict workspace path boundaries, while `run_command` runs via `shell=True` in `cwd` (relying on `[y/N]` confirmation unless `-y` is passed).
