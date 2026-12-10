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


if __name__ == "__main__":
    unittest.main()
