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

## 3. Prioritized TODOs (With "Why We Need It")

### P0 — High Impact, Small Effort (Do First)
- [ ] **Fix memory truncation to keep newest entries + add `loam memory compact`**
  * *Why:* Prevents silent loss of recent notes and stops memory files from turning into contradictory, token-burning clutter.
- [ ] **Add request timeouts & cleaner error handling to `loam/mcp.py`**
  * *Why:* Real external MCP servers (DBs, network APIs) hang or print startup noise; a hung `readline()` shouldn't freeze the whole crew.
- [ ] **Add `--resume <run_dir>` to `loam/engine.py` & `loam/cli.py`**
  * *Why:* Upstream LLM APIs flake mid-run. Resuming from the last completed artifact (`spec.md`, `model.json`, `index.html`) saves time and API spend—and lets you swap models mid-run.
- [ ] **Track tokens, latency & estimated cost in `trace.jsonl` + display in `loam logs`**
  * *Why:* Essential for comparing local open-weight models vs. cloud models and proving cross-model routing actually saves money.

### P1 — Leveling Up Into a Pro Harness
- [ ] **Structured memory entries (TTL, tags, provenance) + Top-K keyword/BM25 retrieval**
  * *Why:* Enables selective forgetting (expiring stale notes), prevents stale-fact contradictions, and keeps prompts lean as memory scales.
- [ ] **Behavioral eval suite (`evals/`)** — 3 memory evals (recall, override/forgetting, poisoning resistance) + 1 seeded-bug `nightshade` security eval
  * *Why:* Moves from "it looks like it works" to measurable proof that memory and cross-model gates actually improve accuracy.
- [ ] **Post-run background reflection (optional)** — after `run_end`, scan `trace.jsonl` / `review_notes.md` and propose 1–2 candidate lessons for the user to approve into `.loam/memory.md`
  * *Why:* Bridges episodic logs → semantic memory safely without adding hot-path latency or risking silent memory poisoning.
- [ ] **Live end-to-end smoke test of `moss`, `nightshade`, `aster`, and `foxglove` in `.venv`**
  * *Why:* Catches real-world prompt, schema, and model-quirk bugs that mocked unit tests never see.

### P2 — Polish & Distribution
- [ ] **Read-only SQL connector guardrails** (or documented `SELECT`-only MCP SQL starter template)
  * *Why:* Business users connecting Postgres/Snowflake/SQLite need confidence an agent can never run `DROP`/`DELETE`/`UPDATE`.
- [ ] **Add `LICENSE` (MIT) + terminal recording GIF in `README.md`**
  * *Why:* Required for real open-source adoption.
- [ ] **Optional 1995 retro visual touch on `docs/index.html`**
  * *Why:* Finishes the WeatherStar 4000 site aesthetic.
