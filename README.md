<p align="center">
  <img src="docs/assets/loam_mark.svg" alt="Loam logo" width="84" />
</p>

<h1 align="center">loam</h1>

<p align="center">
  <strong>A config-driven, model-agnostic multi-agent harness — grow custom AI crews from YAML.</strong>
</p>

Built on [LiteLLM](https://github.com/BerriAI/litellm), `loam` separates the deterministic agent harness (streaming loop, retry shield, crash rollback, workspace sandboxing, unified diff previews, `spawn_subagent`, deterministic gates, and JSONL tracing) from the workflows themselves. Every built-in crew — and any custom crew you write — is a plain YAML file.

---

## Built-In Presets

| Preset | Category | What It Does |
| :--- | :--- | :--- |
| **`moss`** | Coding | Interactive coding REPL + **Coder → Test Gate → Reviewer & Security** crew (also aliased as `moss`) |
| **`sage`** | Research | Deep Research & Fact-Check crew (**Researcher ↔ Skeptic** debate → `brief.md`) |
| **`nightshade`** | Security | Read-only **Security & Architecture Auditor** for your current git diff or repo |
| **`gorse`** | Testing | Test-Writer & QA crew (**Scout → Test Writer → Test Gate → QA Reviewer**) |
| **`bramble`** | Maintenance | Codebase Migration & Docs Crawler (**Mapper → Migrator → Test Gate → Reviewer**) |
| **`aster`** | Data | CSV → Interactive Web App crew (**PM ↔ DS → Python Analysis → Designer → `node --check` + QA**) |
| **`reed`** | Writing | Writing, Spec & Editorial crew (**Outliner ↔ Harsh Editor → Drafter → Copy/Fact Reviewer**) |
| **`foxglove`** | Personal Data | Personal Data & Life-Log Studio (**Storyteller ↔ DS → Interactive Narrative HTML + QA**) |

---

## Quickstart

```bash
python3 -m venv .venv
.venv/bin/pip install -e .
```

Set a provider key in `.env` (OpenRouter, OpenAI, Anthropic, Gemini, Ollama, etc.) and your default model:

```env
OPENROUTER_API_KEY=sk-or-...
LOAM_MODEL=openrouter/openai/gpt-5-mini
```

### Run Built-In Presets

```bash
# List all built-in presets + local .loam/*.yaml workflows
loam list

# Launch Moss interactive coding REPL in any repo
moss
# or one-shot full coding + test gate + security/review crew:
moss "add input validation and unit tests" --test-cmd "pytest" -y

# Read-only security & bug audit on your current git diff
loam nightshade

# Turn any CSV into a standalone offline interactive web app
loam aster data/sales.csv -y

# Turn personal data (Apple Health, Spotify, Netflix) into a narrative story
loam foxglove data/apple_health_daily.csv -y

# Mix models per agent role on any workflow
loam aster data.csv \
  --agent-model pm=openrouter/mistralai/mistral-large-4-0 \
  --agent-model ds=openrouter/deepseek/deepseek-v3.2 \
  --agent-model designer=openrouter/openai/gpt-5-mini -y
```

### Grow Your Own Crew in YAML

```bash
loam init .loam/my_crew.yaml
loam run .loam/my_crew.yaml "describe your task"
```

### Memory, Skills, Logs & MCP Servers

```bash
# Interactive setup (pick default model + toggle default skills)
loam setup

# Persistent project memory (.loam/memory.md) — auto-injected into agents
loam memory add "Always define Net Revenue excluding refunds"
loam memory show

# Pluggable markdown skills (.loam/skills/*.md)
loam skills init revenue_rules
loam skills list
loam aster q4.csv --skill revenue_rules -y

# Inspect trace.jsonl logs from recent runs
loam logs
```

Plug in any **MCP server** (Postgres, SQLite, Snowflake, Slack, GitHub, etc.) right inside your workflow YAML:

```yaml
mcp_servers:
  sqlite:
    command: npx
    args: ["-y", "@modelcontextprotocol/server-sqlite", "data/app.db"]
```

Every YAML workflow defines:
- **`agents:`** — role, system prompt (inline or `.md` file path), optional per-agent `model`, `tools` allowlist, `skills`, and `mcp_servers`.
- **`stages:`** — composable stage primitives (`single`, `debate`, `gate`, `parallel_review`).
- **`memory:` / `skills:` / `mcp_servers:`** — persistent context, domain playbooks, and external connectors.

---

## Development & Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```
