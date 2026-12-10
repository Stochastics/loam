from __future__ import annotations

import csv
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any

MODEL_JSON_PLACEHOLDER = "__MODEL_JSON__"


def _is_number(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False


def summarize_csv(csv_path: Path, sample_rows: int = 5) -> str:
    """Create a deterministic markdown summary of a CSV file using stdlib only."""
    with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)

    if not fieldnames:
        return f"# Data Preview: {csv_path.name}\n\n(Empty CSV or missing header row.)\n"

    row_count = len(rows)
    lines = [
        f"# Data Preview: {csv_path.name}",
        "",
        f"- **Rows:** {row_count}",
        f"- **Columns ({len(fieldnames)}):** {', '.join(fieldnames)}",
        "",
        "## Column Summary",
        "| Column | Inferred Type | Missing | Sample Values |",
        "| --- | --- | ---: | --- |",
    ]
    for col in fieldnames:
        raw_vals = [(r.get(col) or "").strip() for r in rows]
        non_empty = [v for v in raw_vals if v != ""]
        missing = row_count - len(non_empty)
        if not non_empty:
            col_type = "empty"
        elif all(_is_number(v) for v in non_empty):
            col_type = "numeric"
        else:
            col_type = f"categorical ({len(set(non_empty))} unique)"
        samples = list(dict.fromkeys(non_empty))[:4]
        lines.append(f"| {col} | {col_type} | {missing} | {', '.join(samples) if samples else '(none)'} |")

    lines.extend(["", f"## First {min(sample_rows, row_count)} Rows", ""])
    if rows:
        lines.append("| " + " | ".join(fieldnames) + " |")
        lines.append("| " + " | ".join(["---"] * len(fieldnames)) + " |")
        for row in rows[:sample_rows]:
            vals = [(row.get(col) or "").replace("|", "\\|").strip() for col in fieldnames]
            lines.append("| " + " | ".join(vals) + " |")
    else:
        lines.append("(No data rows.)")
    return "\n".join(lines) + "\n"


def summarize_model_schema(model_path: Path, max_chars: int = 3500) -> str:
    """Create a compact structural + sample-value summary of model.json for QA reviewers."""
    if not model_path.exists():
        return "(model.json not found)"
    try:
        data = json.loads(model_path.read_text(encoding="utf-8", errors="replace"))
    except Exception as exc:
        return f"(invalid model.json: {exc})"

    def _shrink(obj: Any, depth: int = 0) -> Any:
        if depth >= 4:
            if isinstance(obj, dict):
                return f"<dict keys={list(obj.keys())[:8]}>"
            if isinstance(obj, list):
                return f"<list len={len(obj)}>"
            return obj
        if isinstance(obj, dict):
            items = list(obj.items())
            out = {str(k): _shrink(v, depth + 1) for k, v in items[:15]}
            if len(items) > 15:
                out["..."] = f"+{len(items) - 15} more keys"
            return out
        if isinstance(obj, list):
            if not obj:
                return []
            if all(isinstance(x, (str, int, float, bool, type(None))) for x in obj):
                return obj if len(obj) <= 10 else [*obj[:8], f"... (+{len(obj) - 8} more, len={len(obj)})"]
            sample = [_shrink(x, depth + 1) for x in obj[:2]]
            if len(obj) > 2:
                sample.append(f"... (+{len(obj) - 2} more items, len={len(obj)})")
            return sample
        if isinstance(obj, str) and len(obj) > 120:
            return obj[:117] + "..."
        return obj

    text = json.dumps(_shrink(data), indent=2, ensure_ascii=False)
    if len(text) > max_chars:
        return text[:max_chars] + "\n... (truncated)"
    return text


def inject_model_json(html_path: Path, model_path: Path) -> bool:
    """Replace __MODEL_JSON__ in index.html with the real contents of model.json."""
    if not html_path.exists() or not model_path.exists():
        return False
    html = html_path.read_text(encoding="utf-8", errors="replace")
    if MODEL_JSON_PLACEHOLDER not in html:
        return False
    parsed = json.loads(model_path.read_text(encoding="utf-8"))
    compact_json = json.dumps(parsed, ensure_ascii=False).replace("</", "<\\/")
    updated = re.sub(
        r"""(['"])__MODEL_JSON__\1|__MODEL_JSON__""",
        lambda _: compact_json,
        html,
    )
    html_path.write_text(updated, encoding="utf-8")
    return True


def validate_html_js(html_path: Path) -> tuple[bool, str]:
    """Deterministically validate index.html, file:// safety, and inline JS syntax with exact HTML line numbers."""
    if not html_path.exists():
        return False, "index.html does not exist."

    content = html_path.read_text(encoding="utf-8", errors="replace")
    if "<html" not in content.lower():
        return False, "index.html is missing an <html> tag."
    if MODEL_JSON_PLACEHOLDER in content:
        return False, "index.html still contains an unreplaced __MODEL_JSON__ placeholder."

    script_matches = list(
        re.finditer(
            r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>",
            content,
            flags=re.IGNORECASE | re.DOTALL,
        )
    )
    if not script_matches:
        return False, "index.html contains no inline <script> block."

    html_lines = content.splitlines()
    errors: list[str] = []
    for idx, match in enumerate(script_matches, start=1):
        code = match.group(1)
        if re.search(r"""\bfetch\s*\(\s*['"](?:\./)?(?:data\.csv|model\.json)['"]""", code, flags=re.IGNORECASE):
            errors.append(
                f"Script block #{idx} calls fetch() on a local file, which fails over file://. "
                "Use `<script>window.MODEL_DATA = __MODEL_JSON__;</script>` instead."
            )

    node_bin = shutil.which("node")
    if not node_bin:
        if errors:
            return False, "\n\n".join(errors)
        return True, f"HTML looks valid ({len(script_matches)} script block(s)); node not installed for syntax check."

    for idx, match in enumerate(script_matches, start=1):
        code = match.group(1)
        script_start_line = content.count("\n", 0, match.start(1)) + 1
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(code)
            tmp_js = Path(tf.name)
        try:
            proc = subprocess.run([node_bin, "--check", str(tmp_js)], capture_output=True, text=True, timeout=10)
            if proc.returncode != 0:
                err_text = (proc.stderr or proc.stdout).strip()
                line_match = re.search(rf"{re.escape(str(tmp_js))}:(\d+)", err_text)
                if line_match:
                    tmp_line = int(line_match.group(1))
                    html_line = script_start_line + tmp_line - 1
                    err_text = err_text.replace(f"{tmp_js}:{tmp_line}", f"index.html:{html_line}")
                    lo = max(1, html_line - 2)
                    hi = min(len(html_lines), html_line + 2)
                    snippet = "\n".join(
                        f"{'>>>' if ln == html_line else '   '} {ln:4d}: {html_lines[ln - 1]}"
                        for ln in range(lo, hi + 1)
                    )
                    errors.append(
                        f"Script block #{idx} JS syntax error at index.html:{html_line}:\n"
                        f"{err_text}\n\nContext in index.html:\n{snippet}"
                    )
                else:
                    errors.append(f"Script block #{idx} JS syntax error:\n{err_text}")
        finally:
            tmp_js.unlink(missing_ok=True)

    if errors:
        return False, "\n\n".join(errors)
    return True, f"PASS: node --check succeeded on {len(script_matches)} inline <script> block(s) ({len(html_lines)} lines)."


def capture_git_changes(cwd: Path, max_chars: int = 18_000) -> str:
    """Capture current git status + unified diff + untracked file previews."""
    try:
        status = subprocess.run(["git", "status", "--short"], cwd=cwd, capture_output=True, text=True, timeout=10)
        if status.returncode != 0:
            return "(not a git repository)"
        diff = subprocess.run(["git", "diff", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=15)
        if diff.returncode != 0:
            diff = subprocess.run(["git", "diff"], cwd=cwd, capture_output=True, text=True, timeout=15)
    except Exception as exc:
        return f"(git error: {exc})"

    parts: list[str] = []
    if status.stdout.strip():
        parts.append("## git status\n" + status.stdout.strip())
    if diff.stdout.strip():
        parts.append("## git diff\n" + diff.stdout.strip())
    if not parts:
        return "(no uncommitted git changes)"
    joined = "\n\n".join(parts)
    if len(joined) > max_chars:
        return joined[:max_chars] + f"\n... [truncated {len(joined) - max_chars} chars]"
    return joined


def run_validator(
    validator_name: str,
    workspace: Path,
    cfg: dict[str, Any],
    context_vars: dict[str, str],
) -> tuple[bool, str]:
    """Run a named deterministic validator/gate against the workspace."""
    if validator_name == "shell":
        raw_cmd = str(cfg.get("command") or "").format_map(_SafeDict(context_vars)).strip()
        if not raw_cmd:
            return True, "(no command configured; gate skipped)"
        try:
            proc = subprocess.run(
                raw_cmd,
                shell=True,
                cwd=workspace,
                capture_output=True,
                text=True,
                timeout=int(cfg.get("timeout", 120)),
            )
        except subprocess.TimeoutExpired:
            return False, f"Gate command timed out: {raw_cmd}"
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        if len(out) > 6000:
            out = out[:6000] + "\n... [truncated]"
        if proc.returncode == 0:
            return True, f"PASS ({raw_cmd}):\n{out}" if out else f"PASS ({raw_cmd})"
        return False, f"FAIL (exit {proc.returncode}: {raw_cmd}):\n{out}"

    if validator_name == "html_js":
        html_path = workspace / str(cfg.get("html_file", "index.html"))
        model_path = workspace / str(cfg.get("model_file", "model.json"))
        if model_path.exists():
            inject_model_json(html_path, model_path)
        return validate_html_js(html_path)

    if validator_name == "files_exist":
        files = cfg.get("files") or []
        problems: list[str] = []
        for fname in files:
            p = workspace / str(fname)
            if not p.exists() or p.stat().st_size == 0:
                problems.append(f"Missing or empty file: {fname}")
            elif p.suffix == ".json":
                try:
                    json.loads(p.read_text(encoding="utf-8"))
                except Exception as exc:
                    problems.append(f"Invalid JSON in {fname}: {exc}")
        if problems:
            return False, "\n".join(problems)
        return True, f"PASS: verified {', '.join(str(f) for f in files)}"

    return False, f"Unknown validator: '{validator_name}'"


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return ""
