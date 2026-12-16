<p align="center">
  <img src="docs/assets/loam_mark.svg" alt="Loam logo" width="84" />
</p>

<h1 align="center">loam</h1>

<p align="center">
  <strong>A lightweight, model-agnostic multi-agent harness — grow verifiable AI crews from plain YAML.</strong>
</p>

<p align="center">
  <a href="https://stochastics.github.io/loam/">Live Site (WeatherStar 4000 Edition)</a> ·
  <a href="ROADMAP.md">Architecture &amp; Roadmap</a> ·
  <a href="examples/">Examples</a> ·
  <a href="evals/">Eval Suites</a>
</p>

Built on [LiteLLM](https://github.com/BerriAI/litellm), `loam` separates the deterministic agent harness (streaming loop, retry shield, crash rollback, workspace sandboxing, unified diff previews, read-only `spawn_subagent`, deterministic gates, tamper-evident receipts, smart memory, and evals) from the workflows themselves. Every built-in crew — and any custom crew you write — is a plain YAML file.

---

## Why Loam?

- **Cross-model verification, not self-grading:** Pit different model families against each other (OpenAI, Anthropic, Gemini, DeepSeek, Mistral, local Ollama) backed by hard deterministic gates (`pytest`, `node --check`, Python validators).
- **Tamper-evident auditability:** Every run emits a full `trace.jsonl` (prompts, tool I/O, tokens, latency, USD cost) and a cryptographically hashed **`receipt.json`** verified with `loam verify`.
- **Declarative evals & model racing:** Benchmark single-vendor vs. two-vendor bug-catch rates with `loam eval`, or freeze earlier stages and race multiple models side-by-side with `loam replay`.
- **Git-native smart memory (`H(M)`):** Plain `.loam/memory.md` with TTL, provenance tags, **Memory Entropy `H(M)`** health scoring, BM25 Top-K retrieval, LLM compaction, and human-gated post-run lesson proposals.
- **Zero-bloat extensibility:** Drop custom tools into `.loam/tools/*.py`, Markdown playbooks into `.loam/skills/*.md`, or stdio MCP servers into 3 lines of YAML.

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

# Mix models per agent role on any workflow
loam aster data.csv \
  --agent-model pm=openrouter/mistralai/mistral-large-4-0 \
  --agent-model ds=openrouter/deepseek/deepseek-v3.2 \
  --agent-model designer=openrouter/openai/gpt-5-mini -y
```

### Resume, Verify, Eval & Race Models

```bash
# Resume an interrupted run from its last completed stage (auto-infers workflow)
loam --resume runs/<run_folder>
loam --resume runs/<run_folder> --from design

# Inspect audit timeline, tokens, latency, and USD cost
loam logs
loam logs runs/<run_folder>

# Cryptographically verify receipt.json & all output artifacts (exits 1 if tampered)
loam verify runs/<run_folder>

# Run declarative YAML eval suites (single-vendor vs. two-vendor benchmarks)
loam eval evals/adversarial_security.yaml --model openrouter/openai/gpt-5-mini
loam eval evals/adversarial_security.yaml \
  --model openrouter/openai/gpt-5-mini \
  --agent-model reviewer=openrouter/anthropic/claude-sonnet-5.5 \
  --agent-model security=openrouter/google/gemini-2.5-flash

# Freeze earlier stages and A/B race multiple models on isolated clones
loam replay runs/<run_folder> --from synthesize \
  --models openrouter/openai/gpt-5-mini,openrouter/google/gemini-2.5-flash
```

### Smart Memory, Skills, Plugins & MCP

```bash
# Interactive setup (pick default model + toggle default skills)
loam setup

# Git-native smart memory (.loam/memory.md) with TTL, tags & Memory Entropy H(M)
loam memory add "Always define Net Revenue excluding refunds" --ttl 90 --tags finance
loam memory status                   # inspect H(M) entropy health score
loam memory prune                    # drop expired TTL entries & exact duplicates
loam memory compact                  # LLM consolidation pass with diff preview
loam memory reflect runs/<folder>    # propose durable lessons from trace.jsonl ([y/N] gated)

# Pluggable markdown skills (.loam/skills/*.md)
loam skills init revenue_rules
loam aster q4.csv --skill revenue_rules -y
```

Drop custom Python tools into **`.loam/tools/*.py`** (exposing `register_tools(root) -> list[Tool]` or `TOOLS`) or wire any **stdio MCP server** in YAML:

```yaml
mcp_servers:
  sqlite:
    command: npx
    args: ["-y", "@modelcontextprotocol/server-sqlite", "data/app.db"]
    timeout: 30
```

### Grow Your Own Crew in YAML

```bash
loam init .loam/my_crew.yaml
loam run .loam/my_crew.yaml "describe your task"
```

Every YAML workflow defines:
- **`agents:`** — role, system prompt (inline or `.md` file path), optional per-agent `model`, `tools` allowlist (built-in + `.loam/tools/*.py` plugins), `skills`, and `mcp_servers`.
- **`stages:`** — 5 composable stage primitives (`single`, `debate`, `gate`, `parallel_review`, `checkpoint`).
- **`memory:` / `skills:` / `mcp_servers:`** — persistent context, domain playbooks, and external connectors.

---

## Development & Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```
