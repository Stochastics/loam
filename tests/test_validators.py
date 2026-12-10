import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from loam.validators import inject_model_json, summarize_csv, validate_html_js


class TestValidators(unittest.TestCase):
    def test_summarize_csv_infers_types(self) -> None:
        with TemporaryDirectory() as tmp:
            p = Path(tmp, "sample.csv")
            p.write_text("name,score\nalice,10\nbob,\n", encoding="utf-8")
            md = summarize_csv(p)
            self.assertIn("**Rows:** 2", md)
            self.assertIn("| score | numeric | 1 |", md)

    def test_inject_model_json_and_escape_script(self) -> None:
        with TemporaryDirectory() as tmp:
            html = Path(tmp, "index.html")
            model = Path(tmp, "model.json")
            html.write_text("<html><body><script>window.MODEL_DATA = __MODEL_JSON__;</script></body></html>", encoding="utf-8")
            model.write_text(json.dumps({"note": "</script>safe"}), encoding="utf-8")
            self.assertTrue(inject_model_json(html, model))
            text = html.read_text(encoding="utf-8")
            self.assertNotIn("__MODEL_JSON__", text)
            self.assertIn("<\\/script>safe", text)

    def test_validate_html_js_maps_line_numbers(self) -> None:
        with TemporaryDirectory() as tmp:
            html = Path(tmp, "index.html")
            html.write_text(
                "<!doctype html>\n<html>\n<body>\n<script>\nconst a = 1;\nconst b = (2 + 3));\n</script>\n</body>\n</html>\n",
                encoding="utf-8",
            )
            ok, report = validate_html_js(html)
            self.assertFalse(ok)
            self.assertIn("index.html:6", report)
            self.assertIn(">>>    6: const b = (2 + 3));", report)


if __name__ == "__main__":
    unittest.main()
