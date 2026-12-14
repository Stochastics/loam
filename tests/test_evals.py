import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from loam.cli import main as cli_main
from loam.evals import format_eval_report, load_eval_suite, run_eval_suite


def _usage_resp(content: str, tool_calls=None, p_tok: int = 100, c_tok: int = 25):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    usage = SimpleNamespace(
        prompt_tokens=p_tok,
        completion_tokens=c_tok,
        total_tokens=p_tok + c_tok,
    )
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=usage, model="openai/gpt-4o")


def _tc(tc_id: str, name: str, args: dict):
    return SimpleNamespace(
        id=tc_id,
        type="function",
        function=SimpleNamespace(name=name, arguments=json.dumps(args)),
    )


class TestEvals(unittest.TestCase):
    def test_builtin_eval_suites_load_cleanly(self) -> None:
        evals_dir = Path(__file__).resolve().parent.parent / "evals"
        sec = load_eval_suite(evals_dir / "adversarial_security.yaml")
        self.assertEqual(sec.name, "adversarial_security")
        self.assertEqual(sec.workflow, "nightshade")
        self.assertEqual(len(sec.cases), 4)

        mem = load_eval_suite(evals_dir / "memory_recall.yaml")
        self.assertEqual(mem.name, "memory_recall")
        self.assertEqual(mem.workflow, "sage")
        self.assertEqual(len(mem.cases), 2)

    @patch("loam.harness.litellm.cost_per_token", return_value=(0.0005, 0.0005))
    @patch("loam.harness.litellm.completion")
    def test_eval_runner_grades_cases_and_writes_report(self, mock_completion, _mock_cost) -> None:
        with TemporaryDirectory() as tmp:
            wf_path = Path(tmp, "mini_wf.yaml")
            wf_path.write_text(
                "name: mini_wf\nworkspace: run_dir\nmemory: true\n"
                "agents:\n  worker:\n    tools: [write_file]\n    prompt: Answer concisely.\n"
                "stages:\n"
                "  - id: answer\n    type: single\n    agent: worker\n    prompt: '{task}'\n"
                "artifacts: [out.txt, trace.jsonl]\n",
                encoding="utf-8",
            )
            suite_path = Path(tmp, "mini_eval.yaml")
            suite_path.write_text(
                f"name: mini_eval\nworkflow: {wf_path}\n"
                "cases:\n"
                "  - id: case_pass\n"
                "    task: Write DuckDB to out.txt\n"
                "    memory:\n"
                "      - 'Always prefer DuckDB'\n"
                "    graders:\n"
                "      - type: approved\n        expected: true\n"
                "      - type: files_exist\n        files: [out.txt]\n"
                "      - type: file_contains\n        path: out.txt\n        text: DuckDB\n"
                "      - type: output_contains\n        text: done\n"
                "      - type: output_not_contains\n        text: error\n"
                "      - type: receipt_valid\n"
                "      - type: shell\n        command: 'test -s out.txt'\n"
                "      - type: rubric\n        criteria: Output indicates completion.\n"
                "  - id: case_fail\n"
                "    task: Say hello\n"
                "    graders:\n"
                "      - type: output_contains\n        text: MISSING_SENTINEL\n",
                encoding="utf-8",
            )

            mock_completion.side_effect = [
                # Case 1: tool call -> reply -> rubric judge
                _usage_resp("", [_tc("t1", "write_file", {"path": "out.txt", "content": "Use DuckDB\n"})]),
                _usage_resp("All done!"),
                _usage_resp("PASS — output confirms completion."),
                # Case 2: reply missing sentinel
                _usage_resp("Hello there."),
            ]

            suite = load_eval_suite(suite_path)
            out_json = Path(tmp, "eval_out.json")
            report = run_eval_suite(suite, default_model="openai/gpt-4o", out_path=out_json)

            self.assertEqual(report.passed_count, 1)
            self.assertEqual(report.total_count, 2)
            self.assertAlmostEqual(report.pass_rate, 0.5)
            self.assertEqual(report.total_tokens, 375)
            self.assertAlmostEqual(report.total_cost_usd, 0.003, places=6)
            self.assertTrue(out_json.is_file())
            saved = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved["passed"], 1)
            self.assertEqual(saved["total"], 2)

            text = format_eval_report(report)
            self.assertIn("mini_eval (1/2 passed — 50.0%)", text)
            self.assertIn("[PASS] case_pass", text)
            self.assertIn("[FAIL] case_fail", text)

    @patch("loam.harness.litellm.completion")
    def test_cli_eval_exit_codes(self, mock_completion) -> None:
        with TemporaryDirectory() as tmp:
            wf_path = Path(tmp, "echo_wf.yaml")
            wf_path.write_text(
                "name: echo_wf\nworkspace: run_dir\n"
                "agents:\n  a:\n    tools: []\n    prompt: hi\n"
                "stages:\n  - id: s1\n    type: single\n    agent: a\n    prompt: '{task}'\n",
                encoding="utf-8",
            )
            suite_path = Path(tmp, "ok_eval.yaml")
            suite_path.write_text(
                f"name: ok_eval\nworkflow: {wf_path}\n"
                "cases:\n  - id: c1\n    task: ping\n    graders:\n      - type: output_contains\n        text: pong\n",
                encoding="utf-8",
            )

            mock_completion.side_effect = [_usage_resp("pong")]
            self.assertEqual(cli_main(["eval", str(suite_path), "--model", "openai/gpt-4o"]), 0)

            mock_completion.side_effect = [_usage_resp("nope")]
            self.assertEqual(cli_main(["eval", str(suite_path), "--model", "openai/gpt-4o"]), 1)


if __name__ == "__main__":
    unittest.main()
