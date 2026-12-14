import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from loam.config import load_workflow, resolve_workflow_path
from loam.engine import WorkflowEngine


def _sync_resp(content: str, tool_calls: list | None = None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _tc(tc_id: str, name: str, args: dict):
    return SimpleNamespace(
        id=tc_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(args)),
    )


class TestEngine(unittest.TestCase):
    @patch("loam.harness.litellm.completion")
    def test_debate_single_and_parallel_review_pipeline(self, mock_completion) -> None:
        wf = load_workflow(resolve_workflow_path("aster"))
        with TemporaryDirectory() as tmp:
            csv_file = Path(tmp, "mini.csv")
            csv_file.write_text("day,steps\n2026-01-01,8000\n2026-01-02,9500\n", encoding="utf-8")
            out_dir = Path(tmp, "runs")

            mock_completion.side_effect = [
                # Stage 1: PM <-> DS debate
                _sync_resp("Let's build a Timeline Story. Can you verify row count?"),
                _sync_resp("2 clean rows, no missing values."),
                _sync_resp("", [_tc("c1", "write_file", {"path": "spec.md", "content": "# Story Spec"})]),
                _sync_resp("Locked!\nSPEC_LOCKED"),
                # Stage 2: DS analyze
                _sync_resp(
                    "",
                    [
                        _tc("c2", "write_file", {"path": "analysis.md", "content": "# Analysis"}),
                        _tc("c3", "write_file", {"path": "model.json", "content": '{"format":"story"}'}),
                    ],
                ),
                _sync_resp("Wrote analysis.md and model.json."),
                # Stage 3: Designer index.html
                _sync_resp(
                    "",
                    [
                        _tc(
                            "c4",
                            "write_file",
                            {
                                "path": "index.html",
                                "content": (
                                    "<html><body><script>document.addEventListener('DOMContentLoaded',()=>{const d=window.MODEL_DATA;});</script>"
                                    "<script>window.MODEL_DATA = __MODEL_JSON__;</script></body></html>"
                                ),
                            },
                        )
                    ],
                ),
                _sync_resp("Built index.html."),
                # Stage 4: QA Reviewer approves
                _sync_resp("Passes node --check and spec.\nAPPROVED"),
            ]

            engine = WorkflowEngine(wf, default_model="openai/gpt-4o", stream=False, auto_approve=True)
            res = engine.run(task="Keep it clean", input_path=csv_file, cwd=Path(tmp), out_dir=out_dir)

            self.assertTrue(res.approved)
            self.assertTrue(res.artifacts["index.html"])
            self.assertTrue(res.artifacts["model.json"])
            self.assertTrue(res.artifacts["trace.jsonl"])
            html = (res.workspace / "index.html").read_text(encoding="utf-8")
            self.assertNotIn("__MODEL_JSON__", html)
            self.assertIn('"format": "story"', html)

    @patch("loam.harness.litellm.completion")
    def test_gate_retries_and_recovers(self, mock_completion) -> None:
        with TemporaryDirectory() as tmp:
            wf_path = Path(tmp, "gated.yaml")
            wf_path.write_text(
                "name: gated\nworkspace: cwd\nagents:\n  coder:\n    tools: [write_file]\n    prompt: code\n"
                "stages:\n"
                "  - id: code\n    type: single\n    agent: coder\n    prompt: '{task}'\n"
                "  - id: check\n    type: gate\n    validator: files_exist\n    files: [ok.txt]\n"
                "    on_fail:\n      loop_to: code\n      max_retries: 1\n",
                encoding="utf-8",
            )
            wf = load_workflow(wf_path)
            mock_completion.side_effect = [
                _sync_resp("Forgot to write ok.txt."),
                _sync_resp("", [_tc("c1", "write_file", {"path": "ok.txt", "content": "pass"})]),
                _sync_resp("Fixed!"),
            ]
            engine = WorkflowEngine(wf, default_model="openai/gpt-4o", stream=False, auto_approve=True)
            res = engine.run(task="create ok.txt", cwd=Path(tmp))
            self.assertTrue(res.approved)
            self.assertTrue((Path(tmp) / "ok.txt").exists())

    @patch("loam.harness.litellm.completion")
    def test_resume_skips_completed_stages_and_supports_from_stage(self, mock_completion) -> None:
        with TemporaryDirectory() as tmp:
            wf_path = Path(tmp, "three_step.yaml")
            wf_path.write_text(
                "name: three_step\nworkspace: run_dir\n"
                "agents:\n  worker:\n    tools: [write_file]\n    prompt: work\n"
                "stages:\n"
                "  - id: step1\n    type: single\n    agent: worker\n    prompt: 's1: {task}'\n"
                "  - id: step2\n    type: single\n    agent: worker\n    prompt: 's2: {stage_step1}'\n"
                "  - id: step3\n    type: single\n    agent: worker\n    prompt: 's3: {stage_step2}'\n"
                "artifacts: [out.txt]\n",
                encoding="utf-8",
            )
            wf = load_workflow(wf_path)
            out_dir = Path(tmp, "runs")

            # Run 1: step1 succeeds, step2 crashes mid-run
            mock_completion.side_effect = [
                _sync_resp("step1 done"),
                RuntimeError("simulated provider crash"),
            ]
            engine = WorkflowEngine(wf, default_model="openai/gpt-4o", stream=False, auto_approve=True)
            with self.assertRaises(RuntimeError):
                engine.run(task="build report", cwd=Path(tmp), out_dir=out_dir)

            run_dirs = [p for p in out_dir.iterdir() if p.is_dir()]
            self.assertEqual(len(run_dirs), 1)
            run_dir = run_dirs[0]
            state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["completed_stages"], ["step1"])

            # Run 2: resume skips step1, runs step2 + step3
            mock_completion.side_effect = [
                _sync_resp("step2 done"),
                _sync_resp("", [_tc("c1", "write_file", {"path": "out.txt", "content": "final"})]),
                _sync_resp("step3 done"),
            ]
            res2 = engine.run(cwd=Path(tmp), resume_dir=run_dir)
            self.assertTrue(res2.approved)
            self.assertEqual(res2.skipped_stages, ["step1"])
            self.assertTrue(res2.artifacts["out.txt"])
            self.assertEqual(res2.stage_outputs["step1"], "step1 done")
            self.assertEqual(res2.stage_outputs["step3"], "step3 done")

            # Run 3: --from step3 skips step1 + step2 and re-runs only step3
            mock_completion.side_effect = [_sync_resp("step3 redone")]
            res3 = engine.run(cwd=Path(tmp), resume_dir=run_dir, from_stage="step3")
            self.assertEqual(res3.skipped_stages, ["step1", "step2"])
            self.assertEqual(res3.stage_outputs["step3"], "step3 redone")

            # Invalid from_stage raises ValueError
            with self.assertRaises(ValueError):
                engine.run(cwd=Path(tmp), resume_dir=run_dir, from_stage="nonexistent")

    @patch("loam.harness.litellm.completion")
    def test_cli_resume_auto_infers_workflow(self, mock_completion) -> None:
        from loam.cli import main as cli_main

        with TemporaryDirectory() as tmp:
            run_dir = Path(tmp, "runs", "20261214_sage_demo")
            run_dir.mkdir(parents=True)
            (run_dir / "state.json").write_text(
                json.dumps(
                    {
                        "workflow": "sage",
                        "task": "Evaluate DuckDB",
                        "completed_stages": ["research_debate"],
                        "stage_outputs": {"research_debate": "OUTLINE_LOCKED"},
                        "ctx": {},
                    }
                ),
                encoding="utf-8",
            )
            (run_dir / "outline.md").write_text("# Outline\n", encoding="utf-8")
            (run_dir / "meeting_transcript.md").write_text("# Transcript\n", encoding="utf-8")

            mock_completion.side_effect = [
                _sync_resp("", [_tc("c1", "write_file", {"path": "brief.md", "content": "# Brief"})]),
                _sync_resp("Wrote brief.md."),
            ]
            code = cli_main(["--resume", str(run_dir), "--model", "openai/gpt-4o", "--no-stream", "-y"])
            self.assertEqual(code, 0)
            self.assertTrue((run_dir / "brief.md").exists())

    @patch("loam.harness.litellm.cost_per_token", return_value=(0.001, 0.002))
    @patch("loam.harness.litellm.completion")
    def test_complete_auditability_trace_receipt_and_tamper_detection(
        self, mock_completion, _mock_cost
    ) -> None:
        from loam.cli import _summarize_trace_file, main as cli_main
        from loam.engine import verify_receipt

        def _usage_resp(content: str, tool_calls=None, p_tok=120, c_tok=40):
            msg = SimpleNamespace(content=content, tool_calls=tool_calls or [])
            usage = SimpleNamespace(
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                total_tokens=p_tok + c_tok,
            )
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage, model="openai/gpt-4o")

        with TemporaryDirectory() as tmp:
            in_file = Path(tmp, "input.txt")
            in_file.write_text("source facts\n", encoding="utf-8")
            wf_path = Path(tmp, "audit_wf.yaml")
            wf_path.write_text(
                "name: audit_wf\nworkspace: run_dir\ninput_mode: file\n"
                "agents:\n  writer:\n    tools: [write_file]\n    prompt: write\n"
                "stages:\n"
                "  - id: draft\n    type: single\n    agent: writer\n    prompt: 'Draft: {task}'\n"
                "  - id: check\n    type: gate\n    validator: files_exist\n    files: [report.md]\n"
                "artifacts: [report.md, trace.jsonl]\n",
                encoding="utf-8",
            )
            wf = load_workflow(wf_path)
            mock_completion.side_effect = [
                _usage_resp("", [_tc("w1", "write_file", {"path": "report.md", "content": "# Verified Report\n"})]),
                _usage_resp("Report written cleanly."),
            ]

            engine = WorkflowEngine(wf, default_model="openai/gpt-4o", stream=False, auto_approve=True)
            res = engine.run(task="Audit test", input_path=in_file, cwd=Path(tmp), out_dir=Path(tmp, "runs"))

            self.assertTrue(res.approved)
            self.assertIsNotNone(res.receipt_path)
            assert res.receipt_path is not None
            self.assertTrue(res.receipt_path.is_file())

            # Check trace summary aggregates tokens & cost
            summary = _summarize_trace_file(res.workspace / "trace.jsonl")
            self.assertEqual(summary["llm_calls"], 2)
            self.assertEqual(summary["prompt_tokens"], 240)
            self.assertEqual(summary["completion_tokens"], 80)
            self.assertEqual(summary["total_tokens"], 320)
            self.assertAlmostEqual(summary["cost_usd"], 0.006, places=6)

            # Check full prompt/reply recorded in trace.jsonl
            events = summary["events"]
            start_ev = next(e for e in events if e.get("event") == "agent_start")
            end_ev = next(e for e in events if e.get("event") == "agent_end")
            self.assertEqual(start_ev["prompt"], "Draft: Audit test")
            self.assertEqual(end_ev["reply"], "Report written cleanly.")

            # Receipt verifies cleanly
            ok, errs = verify_receipt(res.receipt_path)
            self.assertTrue(ok, errs)
            self.assertEqual(cli_main(["verify", str(res.workspace)]), 0)

            receipt_data = json.loads(res.receipt_path.read_text(encoding="utf-8"))
            self.assertIn("input.txt", receipt_data["inputs"])
            self.assertIn("report.md", receipt_data["outputs"])
            self.assertIn("trace.jsonl", receipt_data["outputs"])
            self.assertEqual(len(receipt_data["gates"]), 1)
            self.assertTrue(receipt_data["gates"][0]["passed"])

            # Tamper with output artifact -> caught!
            report_file = res.workspace / "report.md"
            original_report = report_file.read_text(encoding="utf-8")
            report_file.write_text("# Tampered Report\n", encoding="utf-8")
            ok_tampered, errs_tampered = verify_receipt(res.receipt_path)
            self.assertFalse(ok_tampered)
            self.assertTrue(any("report.md" in e for e in errs_tampered))
            self.assertEqual(cli_main(["verify", str(res.workspace)]), 1)

            # Restore output, tamper with receipt JSON itself -> caught!
            report_file.write_text(original_report, encoding="utf-8")
            receipt_data["approved"] = False
            res.receipt_path.write_text(json.dumps(receipt_data), encoding="utf-8")
            ok_self, errs_self = verify_receipt(res.receipt_path)
            self.assertFalse(ok_self)
            self.assertTrue(any("receipt_sha256 mismatch" in e for e in errs_self))


if __name__ == "__main__":
    unittest.main()
