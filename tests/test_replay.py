import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from loam.cli import main as cli_main
from loam.replay import format_replay_report, run_stage_replay


def _usage_resp(content: str, tool_calls=None, p_tok: int = 80, c_tok: int = 20):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    usage = SimpleNamespace(prompt_tokens=p_tok, completion_tokens=c_tok, total_tokens=p_tok + c_tok)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage, model="mock/model")


def _tc(tc_id: str, name: str, args: dict):
    return SimpleNamespace(
        id=tc_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(args)),
    )


class TestReplay(unittest.TestCase):
    @patch("loam.harness.litellm.cost_per_token", return_value=(0.0004, 0.0006))
    @patch("loam.harness.litellm.completion")
    def test_stage_replay_races_models_on_isolated_clones(self, mock_completion, _mock_cost) -> None:
        with TemporaryDirectory() as tmp:
            wf_path = Path(tmp, "race_wf.yaml")
            wf_path.write_text(
                "name: race_wf\nworkspace: run_dir\n"
                "agents:\n  worker:\n    tools: [write_file]\n    prompt: work\n"
                "stages:\n"
                "  - id: prep\n    type: single\n    agent: worker\n    prompt: 'prep {task}'\n"
                "  - id: ship\n    type: single\n    agent: worker\n    prompt: 'ship {stage_prep}'\n"
                "  - id: verify\n    type: gate\n    validator: files_exist\n    files: [final.txt]\n"
                "artifacts: [final.txt, trace.jsonl]\n",
                encoding="utf-8",
            )
            src_run = Path(tmp, "runs", "base_run")
            src_run.mkdir(parents=True)
            (src_run / "state.json").write_text(
                json.dumps(
                    {
                        "workflow": "race_wf",
                        "task": "Build widget",
                        "completed_stages": ["prep"],
                        "stage_outputs": {"prep": "frozen spec v1"},
                        "ctx": {},
                    }
                ),
                encoding="utf-8",
            )

            # Model A writes final.txt (PASS); Model B forgets final.txt (FAIL gate)
            mock_completion.side_effect = [
                _usage_resp("", [_tc("a1", "write_file", {"path": "final.txt", "content": "model A"})]),
                _usage_resp("Model A shipped."),
                _usage_resp("Model B forgot to write final.txt."),
            ]

            out_json = Path(tmp, "replay.json")
            report = run_stage_replay(
                src_run,
                from_stage="ship",
                models=["openai/gpt-5-mini", "google/gemini-2.5-flash"],
                workflow_ref=str(wf_path),
                out_dir=Path(tmp, "race_out"),
                out_json=out_json,
                cwd=Path(tmp),
            )

            self.assertEqual(len(report.contestants), 2)
            c_a, c_b = report.contestants
            self.assertTrue(c_a.approved)
            self.assertTrue(c_a.receipt_verified)
            self.assertEqual(c_a.skipped_stages, ["prep"])
            self.assertEqual(c_a.total_tokens, 200)
            self.assertAlmostEqual(c_a.cost_usd, 0.002, places=6)

            self.assertFalse(c_b.approved)
            self.assertTrue(c_b.receipt_verified)
            self.assertEqual(c_b.skipped_stages, ["prep"])

            # Original source run directory was never mutated
            self.assertFalse((src_run / "final.txt").exists())
            self.assertTrue(out_json.is_file())

            table = format_replay_report(report)
            self.assertIn("openai/gpt-5-mini", table)
            self.assertIn("google/gemini-2.5-flash", table)
            self.assertIn("PASS", table)
            self.assertIn("FAIL", table)

    @patch("loam.harness.litellm.completion")
    def test_cli_replay_command(self, mock_completion) -> None:
        with TemporaryDirectory() as tmp:
            src_run = Path(tmp, "runs", "sage_run")
            src_run.mkdir(parents=True)
            (src_run / "state.json").write_text(
                json.dumps(
                    {
                        "workflow": "sage",
                        "task": "Compare engines",
                        "completed_stages": ["research_debate"],
                        "stage_outputs": {"research_debate": "OUTLINE_LOCKED"},
                        "ctx": {},
                    }
                ),
                encoding="utf-8",
            )
            (src_run / "outline.md").write_text("# Outline\n", encoding="utf-8")
            (src_run / "meeting_transcript.md").write_text("# Transcript\n", encoding="utf-8")

            mock_completion.side_effect = [
                _usage_resp("", [_tc("b1", "write_file", {"path": "brief.md", "content": "# Brief 1"})]),
                _usage_resp("Done 1"),
                _usage_resp("", [_tc("b2", "write_file", {"path": "brief.md", "content": "# Brief 2"})]),
                _usage_resp("Done 2"),
            ]
            code = cli_main(
                [
                    "replay",
                    str(src_run),
                    "--from",
                    "synthesize",
                    "--models",
                    "openai/gpt-5-mini,google/gemini-2.5-flash",
                ]
            )
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
