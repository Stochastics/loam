# Read-Only SQL via MCP — Starter Guide (`SELECT`-Only Safety Rails)

Loam's zero-dependency stdio MCP client (`loam/mcp.py`) lets any agent query live SQL databases with 3 lines of YAML — **without ever risking `DROP`, `DELETE`, or `UPDATE`**.

---

## 1. Golden Rule: Enforce Read-Only at Two Layers
1. **Database / connection layer (hardest guarantee):** connect with a read-only DB role (`GRANT SELECT` only) or read-only URI (`?mode=ro` in SQLite, `read_only=True` in DuckDB, `default_transaction_read_only=on` in Postgres).
2. **MCP / Loam layer:** give the analyst agent **only** the MCP query tool (omit `run_command`) and set `timeout: 20` on the MCP server.

---

## 2. Copy-Paste YAML Recipes

### SQLite (Local File — Read-Only)
See the runnable example in [`examples/sql_mcp_analyst/`](../examples/sql_mcp_analyst/):

```yaml
mcp_servers:
  sqlite:
    command: python3
    args: ["mcp_sqlite_server.py", "data/app.db"]   # opens with sqlite3.connect("file:...?mode=ro", uri=True)
    timeout: 20
    requires_confirmation: false
```

Or using the official community SQLite MCP server via `npx`:
```yaml
mcp_servers:
  sqlite:
    command: npx
    args: ["-y", "@modelcontextprotocol/server-sqlite", "--read-only", "data/app.db"]
    timeout: 25
```

### PostgreSQL (Read-Only Role + Connection URI)
Create a dedicated read-only user first:
```sql
CREATE ROLE loam_readonly WITH LOGIN PASSWORD 'strong-secret';
GRANT CONNECT ON DATABASE analytics TO loam_readonly;
GRANT USAGE ON SCHEMA public TO loam_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO loam_readonly;
ALTER ROLE loam_readonly SET default_transaction_read_only = on;
ALTER ROLE loam_readonly SET statement_timeout = '15s';
```

Then wire it into your Loam workflow YAML:
```yaml
mcp_servers:
  postgres:
    command: npx
    args: ["-y", "@modelcontextprotocol/server-postgres", "${POSTGRES_READONLY_URL}"]
    timeout: 25
    requires_confirmation: false
```

### DuckDB (Local Parquet / `.duckdb` — Read-Only)
Connect to a `.duckdb` file in read-only mode (`duckdb.connect("warehouse.duckdb", read_only=True)`) via a tiny 30-line Python MCP server or `uvx mcp-server-motherduck --read-only`:

```yaml
mcp_servers:
  duckdb:
    command: uvx
    args: ["mcp-server-motherduck", "--db-path", "data/warehouse.duckdb", "--read-only"]
    timeout: 30
```

---

## 3. Minimal Agent Pattern (Cross-Model SQL Verification)
Pair a **SQL Analyst** (has MCP read-only access) with a **Skeptic / Finance Reviewer** (read-only, different model family) to catch join fan-outs, NULL traps, and wrong metric definitions before shipping a report:

```yaml
agents:
  analyst:
    role: SQL Analyst
    model: openrouter/openai/gpt-5-mini
    tools: [write_file]
    mcp_servers: [postgres]
    prompt: Query schema first, run SELECT-only queries, and write `report.md` with exact SQL + row counts.

  auditor:
    role: Data Auditor
    model: openrouter/anthropic/claude-sonnet-5.5
    tools: [read_file]
    mcp_servers: [postgres]
    prompt: Independently re-verify the headline numbers and flag any join fan-out or missing filters. End with APPROVED only if numbers match.
```
