# Example: Live SQL Database Analyst via MCP (`sql_analyst.yaml`)

Shows how any team can connect Loam agents directly to a live SQL database via **MCP (`mcp_servers:`)** with built-in cross-model verification:

- **Senior SQL Analyst** (`openai/gpt-5-mini`, MCP-enabled) inspects schemas and runs read-only `SELECT` queries.
- **Data Quality Auditor** (`anthropic/claude-sonnet-5.5`, MCP-enabled) independently re-queries the database to catch common BI traps (like internal test accounts, refunded invoices, and join fan-outs).
- **Executive Report Author** (`google/gemini-2.5-flash-lite`) publishes `report.md` using only numbers that survived audit.

## Run Locally (SQLite — Zero External Infra)

1. Seed the tiny local SQLite database (contains realistic revenue drops + an internal test-account trap):

```bash
cd examples/sql_mcp_analyst
python3 seed_db.py
```

2. Run the crew (requires `uvx` for `mcp-server-sqlite`):

```bash
loam run sql_analyst.yaml "Why did net paid revenue drop in October 2026, and which support issues correlate with contraction or churn?" -y
```

## Swap in SQL Server (MSSQL), Postgres, or Snowflake

Replace the `mcp_servers:` block in `sql_analyst.yaml` — zero Python changes needed:

### Microsoft SQL Server (MSSQL)
```yaml
mcp_servers:
  db:
    command: npx
    args: ["-y", "@executeautomation/database-server", "--sqlserver", "--server", "my-host", "--database", "analytics"]
    env:
      MSSQL_USER: "${MSSQL_USER}"
      MSSQL_PASSWORD: "${MSSQL_PASSWORD}"
    requires_confirmation: false
```

### PostgreSQL
```yaml
mcp_servers:
  db:
    command: npx
    args: ["-y", "@modelcontextprotocol/server-postgres", "postgresql://readonly_user:pass@localhost:5432/mydb"]
    requires_confirmation: false
```

### Guardrails
- Always point MCP servers at a **read-only database user** (`SELECT`-only role).
- Set `requires_confirmation: true` on `mcp_servers.db` if you want Loam to prompt you before every SQL tool call.
