from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from loam.config import list_builtin_presets, load_workflow, resolve_workflow_path


class TestConfig(unittest.TestCase):
    def test_all_eight_builtin_presets_load_cleanly(self) -> None:
        presets = list_builtin_presets()
        names = {p.stem for p in presets}
        expected = {"moss", "sage", "nightshade", "gorse", "bramble", "aster", "reed", "foxglove"}
        self.assertEqual(names, expected)
        for path in presets:
            wf = load_workflow(path)
            self.assertEqual(wf.name, path.stem)
            self.assertTrue(wf.agents, f"{wf.name} has no agents")
            self.assertTrue(wf.stages, f"{wf.name} has no stages")

    def test_resolve_local_workflow_overrides_builtin(self) -> None:
        with TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            local = cwd / ".loam" / "custom.yaml"
            local.parent.mkdir(parents=True)
            local.write_text(
                "name: custom\nagents:\n  a:\n    prompt: hi\nstages:\n  - id: s1\n    type: single\n    agent: a\n",
                encoding="utf-8",
            )
            resolved = resolve_workflow_path("custom", cwd=cwd)
            self.assertEqual(resolved, local.resolve())

    def test_unknown_tool_raises_value_error(self) -> None:
        with TemporaryDirectory() as tmp:
            bad = Path(tmp, "bad.yaml")
            bad.write_text(
                "name: bad\nagents:\n  a:\n    tools: [nonexistent_tool]\n    prompt: hi\n"
                "stages:\n  - id: s1\n    type: single\n    agent: a\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                load_workflow(bad)

    def test_agent_api_base_parsed_and_forwarded_to_litellm(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from loam.engine import WorkflowEngine

        with TemporaryDirectory() as tmp:
            wf_path = Path(tmp, "local_qwen.yaml")
            wf_path.write_text(
                "name: local_qwen\nworkspace: cwd\n"
                "agents:\n  coder:\n    model: openai/qwen3-coder-32b\n    api_base: http://localhost:8080/v1\n    tools: []\n    prompt: hi\n"
                "stages:\n  - id: s1\n    type: single\n    agent: coder\n    prompt: '{task}'\n",
                encoding="utf-8",
            )
            wf = load_workflow(wf_path)
            self.assertEqual(wf.agents["coder"].api_base, "http://localhost:8080/v1")

            captured_kwargs: list[dict] = []

            def fake_completion(**kwargs):
                captured_kwargs.append(kwargs)
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=[]))]
                )

            with patch("loam.harness.litellm.completion", side_effect=fake_completion):
                WorkflowEngine(wf, default_model="openai/qwen3-coder-32b", stream=False, auto_approve=True).run(
                    task="hello", cwd=Path(tmp)
                )

            self.assertEqual(captured_kwargs[0].get("api_base"), "http://localhost:8080/v1")


if __name__ == "__main__":
    unittest.main()
