from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any

RECEIPT_FILENAME = "receipt.json"
MAX_TRACE_TOOL_OUTPUT_CHARS = 4_000


class TraceLogger:
    """Append-only JSONL event log for every stage, turn, LLM call, tool call, and gate."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, event: str, **fields: Any) -> None:
        record = {"ts": datetime.now(timezone.utc).isoformat(), "event": event, **fields}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_receipt_hash(receipt_body: dict[str, Any]) -> str:
    payload = {k: v for k, v in receipt_body.items() if k != "receipt_sha256"}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256_text(canonical)


def verify_receipt(receipt_path: Path) -> tuple[bool, list[str]]:
    """Verify receipt self-hash and SHA-256 hashes of all recorded output artifacts."""
    path = receipt_path.expanduser().resolve()
    if path.is_dir():
        path = path / RECEIPT_FILENAME
    if not path.is_file():
        return False, [f"Receipt not found: {path}"]

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, [f"Failed to parse receipt JSON: {exc}"]

    if not isinstance(data, dict):
        return False, ["Receipt JSON must be an object."]

    errors: list[str] = []
    recorded_self = str(data.get("receipt_sha256") or "")
    expected_self = canonical_receipt_hash(data)
    if not recorded_self or recorded_self != expected_self:
        errors.append(
            f"receipt_sha256 mismatch (recorded={recorded_self[:12]}..., computed={expected_self[:12]}...)"
        )

    workspace = Path(str(data.get("workspace") or path.parent)).expanduser()
    if not workspace.is_dir():
        workspace = path.parent

    outputs = data.get("outputs") or {}
    if isinstance(outputs, dict):
        for rel_name, expected_hash in outputs.items():
            target = workspace / rel_name
            if not target.is_file():
                alt = path.parent / rel_name
                if alt.is_file():
                    target = alt
                else:
                    errors.append(f"Missing output artifact: {rel_name}")
                    continue
            actual = f"sha256:{sha256_file(target)}"
            if actual != str(expected_hash):
                errors.append(
                    f"Modified output '{rel_name}' (recorded={str(expected_hash)[:19]}..., actual={actual[:19]}...)"
                )

    return len(errors) == 0, errors
