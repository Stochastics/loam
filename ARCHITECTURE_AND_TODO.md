# Loam — Architecture Inventory, Honest Risks & Master TODO

Up-to-date engineering snapshot of **what Loam has today**, **what few caveats remain**, and **the final steps to prime-time v1 + `loam-cookbook`**.

---

## 1. Architecture Inventory (Working & Tested Today — 25 Unit Tests)

| Module | What It Does | Key Strength |
| :--- | :--- | :--- |
| `loam/harness.py` | Core LiteLLM tool loop, streaming, auto-retry shield (`stream → sync`), crash rollback, per-call token/latency/USD cost telemetry | Model-agnostic (Ollama, OpenRouter, Anthropic, OpenAI, Gemini) with clean rollback & live usage tracking |
| `loam/tools.py` | Sandboxed `list_files`, `glob_files`, `grep_files`, `read_file`, `write_file`, `edit_file`, `run_command`, unified diffs, read-only `spawn_subagent`, `.loam/tools/*.py` plugin loader | Strict workspace path sandboxing, non-recursive subagents, and zero-fork custom tool plugins (PDF/Excel/DOCX) |
| `loam/config.py` | YAML workflow compiler (`agents:`, `stages:`, `memory:`, `skills:`, `mcp_servers:`), `.loam/*.yaml` overrides, user config | Plain YAML crews — zero hard-coded Python per workflow |
| `loam/engine.py` | 5-stage orchestrator (`single`, `debate`, `gate`, `parallel_review`, `checkpoint`) + atomic `state.json` per-stage `--resume` / `--from` | Cross-model adversarial review, gate-failure fix loops, human checkpoints, and crash-safe resuming |
| `loam/audit.py` | `TraceLogger` (`trace.jsonl`), SHA-256 helpers, canonical `receipt.json` self-hashing, and `verify_receipt()` | Tamper-evident auditability (`loam verify`) for regulated/enterprise workflows |
| `loam/validators.py` | Deterministic gates (`shell`, `files_exist`, `html_js` via `node --check` with exact line mapping), CSV profiler, `model.json` inline injector, git diff capture | Hard non-LLM verification wired directly into the loop |
| `loam/memory.py` | Git-native `.loam/memory.md` with TTL, provenance (`human`/`inferred`), tags, **Memory Entropy `H(M)`**, BM25 Top-K retrieval, `prune`, LLM `compact`, and human-gated `reflect` | Solves forgetting, token bloat, and memory poisoning without a black-box vector DB |
| `loam/skills.py` | Pluggable Markdown playbooks (`.loam/skills/*.md` & `~/.config/loam/skills/*.md`) | Reusable domain rules across workflows |
| `loam/mcp.py` | Zero-dependency stdio JSON-RPC 2.0 MCP client with per-request `timeout:` & clean process teardown | Connects Postgres, SQLite, Snowflake, Slack, GitHub via 3 lines of YAML |
| `loam/evals.py` | Declarative YAML eval runner (`loam eval` + `evals/`) with 8 graders (`approved`, `output_contains`, `files_exist`, `receipt_valid`, `shell`, `rubric`, etc.) | Turns quality into hard scorecards (single-vendor vs. two-vendor bug-catch rates, tokens, USD cost) |
| `loam/replay.py` | Stage Replay & Multi-Model A/B Racing (`loam replay --from <stage> --models m1,m2,m3`) | Freezes earlier stages and races models on isolated clones with side-by-side gate/cost scorecards |
| `loam/cli.py` + `ui.py` | `loam` CLI (`list`, `init`, `setup`, `logs`, `verify`, `eval`, `replay`, `memory`, `skills`, `run`), `moss` REPL, colored diffs, spinner | Clean daily-driver UX |
| `loam/presets/*.yaml` | 8 built-in YAML crews (`moss`, `nightshade`, `aster`, `foxglove`, `sage`, `gorse`, `bramble`, `reed`) | Ready out of the box across coding, security, data, research, testing, migrations, and writing |

---

## 2. Remaining Honest Caveats
1. **Live real-model smoke test & benchmark run (#1):** Unit tests (25 tests) verify every engine mechanic with mocked LLMs; we still need to run the live `loam eval evals/adversarial_security.yaml` benchmark (single-vendor vs. two-vendor) to publish real numbers.
2. **Shell command sandboxing under `-y`:** `write_file`/`edit_file` enforce strict workspace path boundaries, while `run_command` runs via `shell=True` in `cwd` (relying on `[y/N]` confirmation unless `-y` is passed).

---

## 3. Master Priority Checklist (9/14 Done!)

### Phase 1 — Foundation *(6/7 Done)*
1. [ ] **Live end-to-end smoke test & real benchmark run** (`moss`, `nightshade`, `aster`, `foxglove`, + live `loam eval evals/adversarial_security.yaml` single vs. cross-model numbers)
2. [x] **Fix backwards memory truncation** in `loam/memory.py`
3. [x] **Add per-request timeouts & startup cleanup** in `loam/mcp.py`
4. [x] **Add `--resume <run_dir>` & `--from <stage>`** in `loam/engine.py` & `loam/cli.py`
5. [x] **Complete Auditability:** full `trace.jsonl` + tamper-evident `receipt.json` + `loam logs` / `loam verify` (`loam/audit.py`)
6. [x] **Declarative Eval Runner (`loam eval` + `evals/`)** & starter adversarial security + memory benchmarks
7. [x] **Architecture Study PDF** (`docs/loam_deep_dive.pdf` + `scripts/generate_study_pdf.py`)

### Phase 2 — Signature Innovations *(3/3 Done!)*
8. [x] **Git-Native Smart Memory + Memory Entropy `H(M)`** (`loam memory status/prune/compact/reflect`, TTL, provenance, Top-K retrieval)
9. [x] **Stage Replay & Multi-Model A/B Racing** (`loam replay --from <stage> --models m1,m2,m3`)
10. [x] **Human-in-the-Loop Checkpoint Stage (`type: checkpoint`) + Custom Tool Plugins (`.loam/tools/*.py`)**

### Phase 3 — Polish, Book & Launch *(Remaining)*
11. [ ] **Read-only SQL MCP starter guide (`SELECT`-only safety rails for Postgres/SQLite/DuckDB)**
12. [ ] **Add `LICENSE` (MIT) + 15-second terminal GIF + live benchmark table in `README.md`**
13. [ ] **Giant Annotated Code & Theory Walkthrough Book** (`docs/loam_engineering_book.md` + `.pdf`) — full line-by-line code + systems theory once Phase 3 polish lands
14. [ ] **Optional 1995 retro visual touch** on `docs/index.html`

### Phase 4 — Companion Repo (`loam-cookbook`)
15. [ ] **Launch `github.com/Stochastics/loam-cookbook`** — curated book of deep, real-world production playbooks (SQL Server / Postgres / Snowflake MCP, due diligence, compliance/document audit, SRE forensics, PR security gates) + LinkedIn/HN launch post!
