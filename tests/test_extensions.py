import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from loam.cli import _summarize_trace_file
from loam.config import load_workflow
from loam.engine import WorkflowEngine
from loam.mcp import MCPManager, MCPServerConfig
from loam.memory import append_memory, clear_memory, load_memory
from loam.skills import create_starter_skill, discover_skills, load_skills_block

MOCK_MCP_SERVER_CODE = """\
import json, sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    req_id = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}}}
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": [
                    {
                        "name": "query_revenue",
                        "description": "Return mock SQL revenue row.",
                        "inputSchema": {"type": "object", "properties": {"quarter": {"type": "string"}}, "required": ["quarter"]},
                    }
                ]
            },
        }
    elif method == "tools/call":
        args = (msg.get("params") or {}).get("arguments") or {}
        q = args.get("quarter", "Q4")
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "text", "text": f"{q}: $142,000 net revenue"}]},
        }
    else:
        continue
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""


def _sync_resp(content: str, tool_calls: list | None = None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _tc(tc_id: str, name: str, args: dict):
    return SimpleNamespace(
        id=tc_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(args)),
    )


class TestExtensions(unittest.TestCase):
    def test_memory_append_load_and_clear(self) -> None:
        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            append_memory("Always define Net Revenue excluding refunds.", cwd=cwd)
            block = load_memory(cwd, include_global=False)
            self.assertIn("Always define Net Revenue excluding refunds.", block)
            self.assertTrue(clear_memory(cwd=cwd))
            self.assertEqual(load_memory(cwd, include_global=False), "")

    def test_skills_create_discover_and_load(self) -> None:
        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            p = create_starter_skill("revenue_rules", cwd=cwd)
            p.write_text("# Revenue Rules\nExclude refunded invoices from ARR.", encoding="utf-8")
            skills = discover_skills(cwd)
            names = [s.name for s in skills]
            self.assertIn("revenue_rules", names)
            block = load_skills_block(["revenue_rules"], cwd=cwd)
            self.assertIn("Exclude refunded invoices from ARR.", block)

    def test_stdio_mcp_client_discovers_and_executes_tool(self) -> None:
        with TemporaryDirectory() as tmp:
            srv = Path(tmp, "mock_mcp.py")
            srv.write_text(MOCK_MCP_SERVER_CODE, encoding="utf-8")
            cfg = MCPServerConfig(name="sql", command=sys.executable, args=(str(srv),))
            mgr = MCPManager((cfg,), cwd=Path(tmp))
            try:
                tools = mgr.start_all()
                self.assertEqual(len(tools), 1)
                self.assertEqual(tools[0].name, "mcp_sql_query_revenue")
                out = tools[0].handler(quarter="Q4")
                self.assertIn("$142,000 net revenue", out)
            finally:
                mgr.close_all()

    @patch("loam.harness.litellm.completion")
    def test_engine_injects_memory_skills_and_mcp_tools(self, mock_completion) -> None:
        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            srv = cwd / "mock_mcp.py"
            srv.write_text(MOCK_MCP_SERVER_CODE, encoding="utf-8")
            append_memory("Prefer DuckDB for local analytics.", cwd=cwd)
            sk = create_starter_skill("sql_style", cwd=cwd)
            sk.write_text("# SQL Style\nAlways use explicit column lists.", encoding="utf-8")

            wf_path = cwd / "sql_crew.yaml"
            wf_path.write_text(
                f"name: sql_crew\nworkspace: cwd\nskills: [sql_style]\n"
                f"mcp_servers:\n  sql:\n    command: {sys.executable}\n    args: ['{srv}']\n"
                f"agents:\n  analyst:\n    tools: [read_file]\n    prompt: Answer revenue questions.\n"
                f"stages:\n  - id: answer\n    type: single\n    agent: analyst\n    prompt: '{{task}}'\n",
                encoding="utf-8",
            )
            wf = load_workflow(wf_path)

            captured_sys_prompts: list[str] = []

            def fake_completion(**kwargs):
                msgs = kwargs["messages"]
                if not captured_sys_prompts:
                    captured_sys_prompts.append(msgs[0]["content"])
                    return _sync_resp("", [_tc("m1", "mcp_sql_query_revenue", {"quarter": "Q4"})])
                return _sync_resp("Q4 net revenue was $142,000.")

            mock_completion.side_effect = fake_completion
            res = WorkflowEngine(wf, default_model="openai/gpt-4o", stream=False, auto_approve=True).run(
                task="What was Q4 revenue?",
                cwd=cwd,
            )
            self.assertTrue(res.approved)
            self.assertIn("Prefer DuckDB for local analytics.", captured_sys_prompts[0])
            self.assertIn("Always use explicit column lists.", captured_sys_prompts[0])
            self.assertIn("$142,000", res.stage_outputs["answer"])

            trace_info = _summarize_trace_file(cwd / ".loam" / "trace.jsonl")
            self.assertEqual(trace_info["workflow"], "sql_crew")
            self.assertEqual(trace_info["tools"], 1)
            self.assertTrue(trace_info["approved"])


    def test_memory_truncation_preserves_newest_entries(self) -> None:
        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            append_memory("OLDEST_SENTINEL_NOTE " + ("x" * 100), cwd=cwd)
            for i in range(120):
                append_memory(f"filler entry #{i:03d} " + ("y" * 70), cwd=cwd)
            append_memory("NEWEST_SENTINEL_NOTE", cwd=cwd)

            block = load_memory(cwd, include_global=False)
            self.assertIn("... [older memory truncated]", block)
            self.assertIn("NEWEST_SENTINEL_NOTE", block)
            self.assertNotIn("OLDEST_SENTINEL_NOTE", block)
            self.assertLessEqual(len(block), 8_000)

    def test_mcp_request_timeout_and_bad_command_error(self) -> None:
        with TemporaryDirectory() as tmp:
            bad_cfg = MCPServerConfig(name="missing", command="definitely_nonexistent_mcp_binary_xyz")
            bad_mgr = MCPManager((bad_cfg,), cwd=Path(tmp))
            with self.assertRaises(RuntimeError) as ctx:
                bad_mgr.start_all()
            self.assertIn("Failed to start MCP server 'missing'", str(ctx.exception))

            hang_srv = Path(tmp, "hang_mcp.py")
            hang_srv.write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
            hang_cfg = MCPServerConfig(
                name="hung",
                command=sys.executable,
                args=(str(hang_srv),),
                timeout=0.25,
            )
            hang_mgr = MCPManager((hang_cfg,), cwd=Path(tmp))
            try:
                with self.assertRaises(TimeoutError) as tctx:
                    hang_mgr.start_all()
                self.assertIn("timed out", str(tctx.exception))
            finally:
                hang_mgr.close_all()

    def test_smart_memory_metadata_ttl_prune_entropy_and_topk(self) -> None:
        from datetime import date
        from loam.memory import (
            compute_memory_entropy,
            parse_memory_entries,
            project_memory_path,
            prune_memory,
        )

        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            mem_file = project_memory_path(cwd)
            mem_file.parent.mkdir(parents=True, exist_ok=True)
            mem_file.write_text(
                "# Loam Memory\n\n"
                "- [2025-01-01] [ttl:30d] [tags:temp] Temporary sprint workaround.\n"
                "- [2026-06-01] [tags:warehouse] Primary analytics warehouse is Snowflake.\n"
                "- [2026-11-15] [tags:warehouse] Primary analytics warehouse is Snowflake.\n"
                "- [2026-12-01] [src:inferred] [ttl:90d] [tags:warehouse,duckdb] We migrated off Snowflake; use DuckDB on S3 Parquet instead.\n"
                "- [2026-12-10] [tags:frontend] Use dark charcoal palette for charts.\n"
                "- [2026-12-11] [tags:ci] Run ruff before pytest in GitHub Actions.\n"
                "- [2026-12-12] [tags:auth] Always rotate OAuth refresh tokens.\n",
                encoding="utf-8",
            )
            today = date(2026, 12, 15)
            raw = mem_file.read_text(encoding="utf-8")
            entries = parse_memory_entries(raw)
            self.assertEqual(len(entries), 7)
            self.assertEqual(entries[3].source, "inferred")
            self.assertEqual(entries[3].ttl_days, 90)
            self.assertEqual(entries[3].tags, ("warehouse", "duckdb"))

            # Entropy detects staleness (expired), redundancy (dup), and contradiction (override)
            health = compute_memory_entropy(raw, today=today)
            self.assertEqual(health.expired_entries, 1)
            self.assertGreater(health.staleness, 0.0)
            self.assertGreater(health.redundancy, 0.0)
            self.assertGreater(health.contradiction_pressure, 0.0)
            self.assertGreater(health.entropy, 0.25)

            # load_memory excludes expired TTL entry and Top-K pulls relevant DuckDB/warehouse entries
            loaded = load_memory(cwd, include_global=False, query="DuckDB warehouse analytics", top_k=2, today=today)
            self.assertNotIn("Temporary sprint workaround", loaded)
            self.assertIn("DuckDB", loaded)
            self.assertNotIn("dark charcoal palette", loaded)

            # prune_memory removes 1 expired + 1 exact duplicate
            removed, kept, diff = prune_memory(cwd=cwd, today=today)
            self.assertEqual(removed, 2)
            self.assertEqual(kept, 5)
            self.assertIn("- [2025-01-01]", diff)

    @patch("loam.harness.litellm.completion")
    def test_smart_memory_compact_and_reflect(self, mock_completion) -> None:
        from datetime import date
        from loam.memory import compact_memory, project_memory_path, propose_lessons_from_run

        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            mem_file = project_memory_path(cwd)
            mem_file.parent.mkdir(parents=True, exist_ok=True)
            mem_file.write_text(
                "# Loam Memory\n\n"
                "- [2026-01-01] Primary analytics warehouse is Snowflake.\n"
                "- [2026-02-01] Primary analytics warehouse is Snowflake.\n"
                "- [2026-12-01] We migrated off Snowflake; use DuckDB instead.\n",
                encoding="utf-8",
            )
            mock_completion.side_effect = [
                _sync_resp("- [2026-12-01] [tags:warehouse] Primary analytics engine is DuckDB (migrated from Snowflake)."),
                _sync_resp(
                    json.dumps([{"text": "Always run node --check on generated HTML.", "tags": ["qa", "js"], "ttl_days": 90}])
                ),
            ]
            before, after, diff = compact_memory(
                model="openai/gpt-4o",
                cwd=cwd,
                today=date(2026, 12, 15),
                dry_run=False,
            )
            self.assertLess(after.entropy, before.entropy)
            self.assertEqual(after.total_entries, 1)
            self.assertIn("DuckDB", diff)

            # Reflect proposes lessons from trace.jsonl without auto-writing
            run_dir = Path(tmp, "run1")
            run_dir.mkdir()
            (run_dir / "trace.jsonl").write_text(
                json.dumps({"ts": "2026-12-15T00:00:00Z", "event": "gate", "stage": "qa", "passed": False, "report": "node --check failed"}) + "\n",
                encoding="utf-8",
            )
            lessons = propose_lessons_from_run(run_dir, model="openai/gpt-4o")
            self.assertEqual(len(lessons), 1)
            self.assertEqual(lessons[0].source, "inferred")
            self.assertEqual(lessons[0].ttl_days, 90)
            self.assertIn("node --check", lessons[0].text)
            # Confirm reflect did NOT auto-write to memory.md
            self.assertNotIn("node --check", mem_file.read_text(encoding="utf-8"))

    @patch("loam.harness.litellm.completion")
    def test_checkpoint_stage_pauses_and_resumes_and_custom_tool_plugin_runs(self, mock_completion) -> None:
        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            # 1) Create a custom tool plugin in .loam/tools/calc_plugin.py
            tools_dir = cwd / ".loam" / "tools"
            tools_dir.mkdir(parents=True)
            (tools_dir / "calc_plugin.py").write_text(
                "from pathlib import Path\n"
                "from loam.tools import Tool\n\n"
                "def register_tools(root: Path):\n"
                "    def compute_ltv(loan: float, value: float) -> str:\n"
                "        return f'LTV={loan / value * 100:.2f}%'\n"
                "    return [Tool(\n"
                "        name='compute_ltv',\n"
                "        description='Compute loan-to-value percentage.',\n"
                "        parameters={'type': 'object', 'properties': {'loan': {'type': 'number'}, 'value': {'type': 'number'}}, 'required': ['loan', 'value']},\n"
                "        handler=compute_ltv,\n"
                "    )]\n",
                encoding="utf-8",
            )

            # 2) Workflow using the custom plugin tool + a human checkpoint stage
            wf_path = cwd / "deal.yaml"
            wf_path.write_text(
                "name: deal\nworkspace: run_dir\n"
                "agents:\n"
                "  analyst:\n"
                "    tools: [compute_ltv, write_file]\n"
                "    prompt: Analyze the deal.\n"
                "stages:\n"
                "  - id: extract\n"
                "    type: single\n"
                "    agent: analyst\n"
                "    prompt: 'Extract metrics for {task}'\n"
                "  - id: signoff\n"
                "    type: checkpoint\n"
                "    message: 'Verify ledger before drafting memo'\n"
                "    files: [ledger.txt]\n"
                "    require_human: true\n"
                "  - id: draft\n"
                "    type: single\n"
                "    agent: analyst\n"
                "    prompt: 'Draft final memo'\n"
                "artifacts: [ledger.txt, memo.txt]\n",
                encoding="utf-8",
            )
            wf = load_workflow(wf_path)

            # Run 1: extract calls plugin tool compute_ltv + writes ledger.txt, then checkpoint PAUSES
            mock_completion.side_effect = [
                _sync_resp("", [_tc("p1", "compute_ltv", {"loan": 4500000, "value": 5800000})]),
                _sync_resp("", [_tc("p2", "write_file", {"path": "ledger.txt", "content": "LTV=77.59%"})]),
                _sync_resp("Extracted ledger."),
            ]
            engine_pause = WorkflowEngine(
                wf,
                default_model="openai/gpt-4o",
                stream=False,
                auto_approve=True,
                confirm_checkpoint=lambda sid, msg, files: False,
            )
            res1 = engine_pause.run(task="Harborview", cwd=cwd, out_dir=cwd / "runs")
            self.assertFalse(res1.approved)
            self.assertTrue((res1.workspace / "ledger.txt").is_file())
            self.assertFalse((res1.workspace / "memo.txt").exists())  # draft halted!

            # Run 2: human approves checkpoint on --resume -> skips extract, runs draft!
            mock_completion.side_effect = [
                _sync_resp("", [_tc("p3", "write_file", {"path": "memo.txt", "content": "Approved memo"})]),
                _sync_resp("Draft complete."),
            ]
            engine_go = WorkflowEngine(
                wf,
                default_model="openai/gpt-4o",
                stream=False,
                auto_approve=True,
                confirm_checkpoint=lambda sid, msg, files: True,
            )
            res2 = engine_go.run(cwd=cwd, resume_dir=res1.workspace)
            self.assertTrue(res2.approved)
            self.assertEqual(res2.skipped_stages, ["extract"])
            self.assertTrue((res2.workspace / "memo.txt").is_file())

    @patch("loam.harness.litellm.completion")
    def test_memory_namespace_isolates_workflows_in_same_directory(self, mock_completion) -> None:
        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            p_a = append_memory("Client Alpha uses Postgres 16.", cwd=cwd, namespace="alpha")
            p_b = append_memory("Client Beta uses DuckDB.", cwd=cwd, namespace="beta")
            self.assertEqual(p_a.name, "alpha.md")
            self.assertEqual(p_b.name, "beta.md")

            wf_a_path = cwd / "alpha.yaml"
            wf_a_path.write_text(
                "name: alpha_wf\nworkspace: cwd\nmemory:\n  namespace: alpha\n"
                "agents:\n  a:\n    tools: []\n    prompt: Answer.\n"
                "stages:\n  - id: s1\n    type: single\n    agent: a\n    prompt: '{task}'\n",
                encoding="utf-8",
            )
            wf_b_path = cwd / "beta.yaml"
            wf_b_path.write_text(
                "name: beta_wf\nworkspace: cwd\nmemory:\n  namespace: beta\n"
                "agents:\n  a:\n    tools: []\n    prompt: Answer.\n"
                "stages:\n  - id: s1\n    type: single\n    agent: a\n    prompt: '{task}'\n",
                encoding="utf-8",
            )

            seen_prompts: list[str] = []

            def capture(**kwargs):
                seen_prompts.append(kwargs["messages"][0]["content"])
                return _sync_resp("ok")

            mock_completion.side_effect = capture
            WorkflowEngine(load_workflow(wf_a_path), default_model="openai/gpt-4o", stream=False, auto_approve=True).run(
                task="db?", cwd=cwd
            )
            WorkflowEngine(load_workflow(wf_b_path), default_model="openai/gpt-4o", stream=False, auto_approve=True).run(
                task="db?", cwd=cwd
            )

            self.assertIn("Client Alpha uses Postgres 16.", seen_prompts[0])
            self.assertNotIn("Client Beta uses DuckDB.", seen_prompts[0])
            self.assertIn("Client Beta uses DuckDB.", seen_prompts[1])
            self.assertNotIn("Client Alpha uses Postgres 16.", seen_prompts[1])


if __name__ == "__main__":
    unittest.main()
