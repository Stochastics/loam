# Loam Roadmap & Architecture Notes

## Core Philosophy: Infinitely Flexible, Zero Bloat
Keep the core harness tiny (~600–1,000 LOC) and push extensibility to **clean, declarative YAML interfaces** so anyone can wire Loam to databases, APIs, and domain playbooks without forking the engine.

## Next Up (Core Harness)
- [ ] **Logs (`loam logs`)** — clean CLI viewer summarizing `trace.jsonl` (stages, tool calls, gate pass/fail, latency, token/cost summary).
- [ ] **Memory (`memory:` in YAML)** — persistent cross-session `.loam/memory.md` (project conventions, company metric definitions, lessons learned) injected automatically into agents.
- [ ] **Pluggable Skills (`skills:` + `loam setup`)** — drop-in markdown skill files (`.loam/skills/*.md`) configurable via an interactive `loam setup` flow (pick models → toggle skills → ready).
- [ ] **Stage Resuming (`--resume`)** — resume interrupted `run_dir` workflows (`aster`, `foxglove`, `sage`, `reed`) from any completed stage.

## Infinite Extensibility (SQL, APIs & Custom Tools)
- [ ] **MCP Server Support (`mcp_servers:` in YAML)** — plug in any MCP server (Postgres, Snowflake, BigQuery, SQLite, Slack, Linear, Notion, GitHub) with 3 lines of YAML and zero custom Python.
- [ ] **Read-Only SQL Connector (`connectors:` / `query_sql` tool)** — first-class read-only SQLite / Postgres / DuckDB / Snowflake connection string support with automatic schema preview (just like `data_preview.md` for CSVs) and `SELECT`-only safety rails.
- [ ] **Custom Tool Plugins (`.loam/tools/*.py` or YAML shell tools)** — let users register lightweight custom tools and grant them per-agent in YAML with explicit `requires_confirmation` gates.

## Site & Release Polish (`docs/index.html` — WeatherStar 4000 / Weatherwave)
- [ ] Add one curated 1995 retro visual/photo touch to the Weatherwave page.
- [ ] Add `LICENSE` (MIT) and a short terminal GIF in `README.md`.
