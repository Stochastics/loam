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


if __name__ == "__main__":
    unittest.main()
