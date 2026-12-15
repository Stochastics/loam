# Loam Roadmap & Architecture Notes

## Core Philosophy: Infinitely Flexible, Zero Bloat
Keep the core harness tiny (~600–1,000 LOC) and push extensibility to **clean, declarative YAML interfaces** so anyone can wire Loam to databases, APIs, and domain playbooks without forking the engine.

## Next Up (Core Harness)
- [x] **Logs (`loam logs`)** — clean CLI viewer summarizing `trace.jsonl` (stages, tool calls, gate pass/fail, run timeline).
- [x] **Memory (`memory:` in YAML + `loam memory`)** — persistent cross-session `.loam/memory.md` injected automatically into agents.
- [x] **Pluggable Skills (`skills:` + `loam skills` + `loam setup`)** — drop-in markdown skill files (`.loam/skills/*.md`) configurable via interactive `loam setup`.
- [x] **Complete Auditability (`trace.jsonl` + `receipt.json`)** — full tamper-evident record of every run: exact prompts/responses, tool inputs/outputs, model versions, tokens, latency, USD cost, gate verdicts, and SHA-256 hashes of every input & output artifact (`loam verify` + upgraded `loam logs`).
- [x] **Built-in Evals (`loam eval` + `evals/`)** — declarative YAML eval suites with deterministic & rubric graders measuring accuracy, seeded-bug catch rate (single-model vs. cross-model), latency, and cost per run.
- [x] **Stage Resuming (`--resume`)** — resume interrupted `run_dir` workflows (`aster`, `foxglove`, `sage`, `reed`) from any completed stage (plus `--from <stage>` to re-run from a specific stage).
- [x] **Nitty-Gritty Architecture & Code Study PDF** — deep-dive printable engineering guide (`docs/loam_deep_dive.pdf` + `scripts/generate_study_pdf.py`) walking through every module, control loop, data flow, and verification gate.

## Infinite Extensibility (SQL, APIs & Custom Tools)
- [x] **MCP Server Support (`mcp_servers:` in YAML)** — zero-dependency stdio JSON-RPC 2.0 MCP client in `loam/mcp.py`; plug in Postgres, SQLite, Snowflake, Slack, GitHub, etc. with 3 lines of YAML.
- [ ] **Read-Only SQL Connector (`connectors:` / `query_sql` tool)** — first-class read-only SQLite / Postgres / DuckDB / Snowflake connection string support with automatic schema preview (just like `data_preview.md` for CSVs) and `SELECT`-only safety rails.
- [x] **Custom Tool Plugins (`.loam/tools/*.py`) & Checkpoint Stages (`type: checkpoint`)** — drop custom `Tool` plugins (PDF/Excel/DOCX) into `.loam/tools/*.py` and pause workflows mid-run for human sign-off.

## Site & Release Polish (`docs/index.html` — WeatherStar 4000 / Weatherwave)
- [ ] Add one curated 1995 retro visual/photo touch to the Weatherwave page.
- [ ] Add `LICENSE` (MIT) and a short terminal GIF in `README.md`.

## Companion Repo (`loam-cookbook`)
- [ ] Launch a dedicated **`loam-cookbook`** repo with deep, real-world production playbooks (SQL Server/Postgres/Snowflake MCP analytics, diligence, compliance/document audit, SRE forensics) while keeping the core `loam` repo tiny.
