# Loam — Architecture Inventory, Weaknesses, Risks & Prioritized TODOs

This document is an honest engineering audit of **what Loam has today**, **where its real weaknesses and risks are**, and **what to build/refine next — and why**.

---

## 1. What Loam Already Has (Working Today)

| Module | What It Does | Key Strength |
| :--- | :--- | :--- |
| `loam/harness.py` | Core LiteLLM multi-step tool loop, streaming, auto-retry shield (`stream → sync`), crash rollback on failed turns | Model-agnostic (Ollama, OpenRouter, Anthropic, OpenAI, custom endpoints) with clean short-term state rollback |
| `loam/tools.py` | Sandboxed `list_files`, `glob_files`, `grep_files`, `read_file`, `write_file`, `edit_file`, `run_command`, unified diff previews, and read-only `spawn_subagent` | Strict workspace path sandboxing + non-recursive subagents so research doesn't pollute main context |
| `loam/config.py` | YAML workflow loader (`agents:`, `stages:`, `memory:`, `skills:`, `mcp_servers:`), local `.loam/*.yaml` overrides, user defaults | Zero hardcoded Python per crew; anyone can define or override workflows in plain YAML |
| `loam/engine.py` | Generic multi-stage orchestrator (`single`, `debate`, `gate`, `parallel_review`) + `trace.jsonl` event logging | Composable primitives supporting cross-model adversarial review and automatic gate-failure retry loops |
| `loam/validators.py` | Deterministic gates (`shell`, `files_exist`, `html_js` with exact `index.html:<line>` error snippets), CSV summarizer, `model.json` inline injector, git diff capture | Hard non-LLM verification wired directly into the loop ("refuses to ship broken output") |
| `loam/memory.py` | Persistent global (`~/.config/loam/memory.md`) and project (`.loam/memory.md`) memory | Clean namespace separation; read-only to agents by default (strong accidental defense against memory poisoning) |
| `loam/skills.py` | Pluggable markdown skills in `.loam/skills/*.md` and `~/.config/loam/skills/*.md` | Domain playbooks (e.g., revenue definitions, security checklists) stay modular and reusable across presets |
| `loam/mcp.py` | Zero-dependency stdio JSON-RPC 2.0 MCP client + `ToolRegistry` bridge (`mcp_<server>_<tool>`) | Connects Postgres, SQLite, Snowflake, Slack, GitHub, etc. via 3 lines of YAML with zero extra SDK bloat |
| `loam/cli.py` + `loam/ui.py` | `loam` CLI (`list`, `init`, `setup`, `logs`, `memory`, `skills`, `run`, `<preset>`), `moss` interactive coding REPL, truecolor terrain banner, comedic spinner | Clean UX with colored diff approvals (`[y/N/a(ll)]`) and `/crew`, `/review`, `/remember` commands |
| `loam/presets/*.yaml` | 8 built-in YAML crews (`moss`, `nightshade`, `aster`, `foxglove`, `sage`, `gorse`, `bramble`, `reed`) | Immediately useful out of the box across coding, security, data/CSV, personal data, research, testing, migrations, and writing |

---

## 2. Honest Weaknesses & Risks

### A. Memory & Context Risks
1. **Backwards truncation in `loam/memory.py` (Bug / Risk):** `MAX_MEMORY_CHARS = 8_000` slices `combined[:8000]`. Because new notes are appended at the bottom, once memory grows past 8 KB it silently drops the **newest** entries and keeps the **oldest** stale ones.
2. **No selective forgetting or compaction:** No TTL (expiration), no recency weighting, and no consolidation (`loam memory compact`). Over months of use, old facts will contradict newer ones and bloat every system prompt.
3. **No selective retrieval (Top-K):** 100% of `.loam/memory.md` and active skills are pasted into every turn, even when irrelevant to the current task.
4. **Memory poisoning risk (future):** Safe today because agents cannot write to memory autonomously—but if we ever add an agent-callable `remember` tool without human confirmation, provenance tagging (`human` vs. `inferred`), and namespace isolation, untrusted CSVs/web pages could plant permanent prompt injections.

### B. Reliability & Cost Risks
5. **No `--resume` per stage in `loam/engine.py`:** If a flaky upstream provider (like DeepSeek on OpenRouter) times out during Stage 3 of `aster` or `foxglove`, the user has to restart from Stage 1 instead of resuming from `spec.md` / `model.json`.
6. **No token / dollar cost accounting in `trace.jsonl`:** `loam logs` shows stages and tool counts, but doesn't yet track prompt tokens, completion tokens, latency per stage, or estimated USD cost.
7. **MCP stdio robustness:** `StdioMCPClient._request()` currently blocks on `stdout.readline()` without a per-request timeout—a hung external MCP server could stall a run until Ctrl-C.
8. **Shell command sandboxing:** `write_file` / `edit_file` enforce strict workspace path boundaries, but `run_command` runs via `shell=True` in `cwd` (relying on user confirmation when `-y` is not set). With `-y`, a careless model could run destructive commands outside the repo.

### C. Testing & Evaluation Gaps
9. **No behavioral / LLM evals yet:** Unit tests (12 tests) verify mechanics with mocked LLMs, but there are no live/deterministic **evals** measuring:
   - Memory recall, fact overrides, and forgetting
   - Whether cross-model review actually catches seeded bugs
   - End-to-end pass rate of `aster` / `moss` across real models

---

## 3. Master Rank-Ordered Priority List (#1 Most Important → #12 Least)

> **What to do BEFORE the big innovations:** Finish **#1–#5 (Phase 1)** first. They fix real bugs, prove Loam works end-to-end on real models, and lay the exact plumbing (`--resume` + token/cost tracking) that the Phase 2 innovations sit on top of.

### Phase 1 — Foundation First (Do Before Innovations)
1. [ ] **Live end-to-end smoke test in `.venv` (`moss`, `nightshade`, `aster`, `foxglove`)**
   * *Why:* Never build v2 features before running v1 on real tasks & real models—catches prompt, schema, and model-quirk bugs that mocked unit tests miss.
2. [x] **Fix backwards memory truncation in `loam/memory.py`**
   * *Why:* Right now `combined[:8000]` keeps the *oldest* notes and drops the *newest* ones. Quick 10-line bugfix.
3. [x] **Add per-request timeouts & startup error handling in `loam/mcp.py`**
   * *Why:* External MCP servers (Postgres, SQLite, Slack) can hang on `readline()`; a timeout prevents a stalled server from freezing the whole crew.
4. [x] **Add `--resume <run_dir>` per stage in `loam/engine.py` & `loam/cli.py`**
   * *Why:* Saves you whenever an upstream API flakes mid-run—and is the exact prerequisite for `loam replay` (#8).
5. [x] **Complete Auditability: full `trace.jsonl` (prompts, tool I/O, tokens, latency, USD cost) + `receipt.json` (SHA-256 hashes of inputs, outputs, model IDs & gate verdicts) + `loam logs` cost/audit view**
   * *Why:* Enterprise/regulated teams (legal, finance, healthcare) require a complete, verifiable record of *everything* an agent saw, called, and produced—and this is the exact plumbing needed for Evals (#6) and Model Racing (#8).
6. [x] **Declarative Eval Runner (`loam eval` + `evals/`) & Two-Vendor Adversarial Review Benchmarks**
   * *Why:* Turns Loam from "it looks good" into provable engineering—runs YAML eval suites with deterministic + rubric graders to measure accuracy, seeded-bug catch rates (single-model vs. cross-model), latency, and USD cost across models.
7. [x] **Nitty-Gritty Loam Architecture & Code Study PDF (`docs/loam_deep_dive.pdf` + `scripts/generate_study_pdf.py`)**
   * *Why:* Complete end-to-end engineering walkthrough of every module (`harness`, `tools`, `config`, `engine`, `validators`, `memory`, `skills`, `mcp`, `receipt.json`, `eval`), control loops, data flows, and design tradeoffs so you understand every line inside-out (regenerated once Phase 1 lands).
### Phase 2 — Signature Innovations (What Makes Loam Truly Unique)
8. [x] **Git-Native, Diffable Memory + Memory Entropy `H(M)` (`loam memory status` / `compact`, TTL, provenance tags, Top-K retrieval, and post-run proposed lessons)**
   * *Why:* Solves selective forgetting, token explosion, and memory poisoning without a black-box vector DB—every memory change is human-auditable and `git revert`-able. **Memory Entropy `H(M)`** (`0.0–1.0` from staleness + redundancy + contradiction pressure + budget bloat) gives an objective health score that triggers compaction only when disorder crosses a threshold (e.g. `H(M) > 0.65`).
9. [x] **Stage Replay & Multi-Model A/B Racing (`loam replay --from <stage> --models m1,m2,m3`)**
   * *Why:* Freezes Stage 1–2 and races multiple models on Stage 3 from the exact same spec/data, scoring them on deterministic gates, speed, and cost.
10. [ ] **Human-in-the-Loop Checkpoint Stage (`type: checkpoint`) + Custom Tool Plugins (`.loam/tools/*.py`)**
    * *Why:* Lets any regulated workflow pause mid-run for human sign-off on an intermediate artifact (e.g. `fact_ledger.json`) and drop in custom tools (PDF/Excel/DOCX) without touching core Loam.

### Phase 3 — Polish & Distribution (Do Last)
11. [ ] **Read-only SQL MCP starter guide (`SELECT`-only safety rails for Postgres/SQLite/DuckDB)**
    * *Why:* Gives business/ops users a safe, copy-paste path to connect real databases without risking `DROP`/`DELETE`.
12. [ ] **Add `LICENSE` (MIT) + 15-second terminal GIF in `README.md`**
    * *Why:* Makes the GitHub repo immediately welcoming for outside contributors and stars.
13. [ ] **Optional 1995 retro visual touch** on `docs/index.html`
    * *Why:* Pure visual polish on the WeatherStar 4000 site once the core engine is rock-solid.

### Phase 4 — Companion Repo (`loam-cookbook`)
14. [ ] **Create `loam-cookbook` (curated book of complex real-world playbooks)**
    * *Why:* Keeps the core `loam` repo tiny and zero-bloat while showcasing deep, production-grade recipes in a dedicated companion repo (SQL Server / Postgres / Snowflake via MCP, multi-source due diligence, compliance/legal document verification, SRE forensics, automated security & migration pipelines).
