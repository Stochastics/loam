from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

GLOBAL_MEMORY_PATH = Path.home() / ".config" / "loam" / "memory.md"
PROJECT_MEMORY_REL = Path(".loam") / "memory.md"
MAX_MEMORY_CHARS = 8_000


def project_memory_path(cwd: Path | None = None) -> Path:
    return (cwd or Path.cwd()).resolve() / PROJECT_MEMORY_REL


def load_memory(
    cwd: Path | None = None,
    *,
    extra_files: tuple[str, ...] = (),
    include_global: bool = True,
) -> str:
    """Load project memory (.loam/memory.md), optional global memory, and extra YAML memory files."""
    base = (cwd or Path.cwd()).resolve()
    sections: list[str] = []

    if include_global and GLOBAL_MEMORY_PATH.is_file():
        text = GLOBAL_MEMORY_PATH.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            sections.append(f"### Global Memory\n{text}")

    proj = project_memory_path(base)
    if proj.is_file():
        text = proj.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            sections.append(f"### Project Memory ({PROJECT_MEMORY_REL.as_posix()})\n{text}")

    for rel in extra_files:
        p = Path(rel).expanduser()
        if not p.is_absolute():
            p = base / p
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                sections.append(f"### Memory ({rel})\n{text}")

    if not sections:
        return ""
    combined = "## Persistent Memory\n\n" + "\n\n".join(sections)
    if len(combined) > MAX_MEMORY_CHARS:
        return combined[:MAX_MEMORY_CHARS] + "\n... [memory truncated]"
    return combined


def append_memory(note: str, *, cwd: Path | None = None, global_scope: bool = False) -> Path:
    """Append a timestamped bullet entry to project or global memory.md."""
    target = GLOBAL_MEMORY_PATH if global_scope else project_memory_path(cwd)
    target.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    entry = f"- [{ts}] {note.strip()}\n"
    if not target.exists():
        header = "# Loam Memory\n\n"
        target.write_text(header + entry, encoding="utf-8")
    else:
        with target.open("a", encoding="utf-8") as fh:
            fh.write(entry)
    return target


def clear_memory(*, cwd: Path | None = None, global_scope: bool = False) -> bool:
    target = GLOBAL_MEMORY_PATH if global_scope else project_memory_path(cwd)
    if target.exists():
        target.unlink()
        return True
    return False
