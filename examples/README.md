# Loam Examples

Runnable, real-world multi-agent workflows showing how individuals, engineering teams, and organizations use **Loam** with plain YAML, cross-model checks, deterministic gates, memory, skills, and MCP servers.

Every example includes its **YAML workflow**, **README**, optional **`.loam/` memory & skills**, and tiny sample inputs — no generated `runs/` outputs are checked in.

| Example | Use Case | Loam Features Demonstrated | Run From |
| :--- | :--- | :--- | :--- |
| [**`strategy_diligence/`**](strategy_diligence/) | Executive build-vs-buy & cloud cost due diligence | Cross-model `debate` (GPT vs. Claude → Gemini), `.loam/memory.md`, `skills:` | `cd examples/strategy_diligence` |
| [**`sql_mcp_analyst/`**](sql_mcp_analyst/) | Natural-language BI & anomaly investigation against a live SQL database | `mcp_servers:` (SQLite runnable locally + drop-in **SQL Server / Postgres** configs), `debate`, `single` | `cd examples/sql_mcp_analyst` |
| [**`code_review_gate/`**](code_review_gate/) | Autonomous bugfix + Security & Architecture PR audit | Deterministic `gate` (`unittest` loop-back), `parallel_review`, `.loam/memory.md` | `cd examples/code_review_gate` |
| [**`incident_postmortem/`**](incident_postmortem/) | SRE root-cause investigation & blameless postmortem from logs/metrics | Evidence-checked `debate`, multi-file log/diff forensics, structured `postmortem.md` | `cd examples/incident_postmortem` |

## Prerequisites

1. Install Loam (or use the repo virtualenv `../../.venv/bin/loam`).
2. Set your API key (e.g. `OPENROUTER_API_KEY` in `.env` or your shell).
3. Override any agent's model on the fly without editing YAML:

```bash
loam run workflow.yaml "Your task" --agent-model skeptic=openrouter/deepseek/deepseek-v3.2 -y
```
