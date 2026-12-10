from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

GLOBAL_SKILLS_DIR = Path.home() / ".config" / "loam" / "skills"
PROJECT_SKILLS_REL = Path(".loam") / "skills"
MAX_SKILLS_CHARS = 12_000


@dataclass(frozen=True)
class Skill:
    name: str
    path: Path
    summary: str
    content: str
    scope: str  # project | global | custom


def _first_summary_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if stripped:
            return stripped[:90]
    return "(empty skill)"


def discover_skills(cwd: Path | None = None) -> list[Skill]:
    """Discover markdown skill files from .loam/skills/ (project) and ~/.config/loam/skills/ (global)."""
    base = (cwd or Path.cwd()).resolve()
    found: dict[str, Skill] = {}

    if GLOBAL_SKILLS_DIR.is_dir():
        for p in sorted(GLOBAL_SKILLS_DIR.glob("*.md")):
            text = p.read_text(encoding="utf-8", errors="replace").strip()
            found[p.stem] = Skill(p.stem, p.resolve(), _first_summary_line(text), text, "global")

    proj_dir = base / PROJECT_SKILLS_REL
    if proj_dir.is_dir():
        for p in sorted(proj_dir.glob("*.md")):
            text = p.read_text(encoding="utf-8", errors="replace").strip()
            # Project skills override global skills of the same name
            found[p.stem] = Skill(p.stem, p.resolve(), _first_summary_line(text), text, "project")

    return [found[k] for k in sorted(found)]


def load_skills_block(
    skill_refs: tuple[str, ...] | list[str],
    *,
    cwd: Path | None = None,
) -> str:
    """Resolve skill names or markdown file paths and format them as a prompt block."""
    if not skill_refs:
        return ""
    base = (cwd or Path.cwd()).resolve()
    discovered = {s.name: s for s in discover_skills(base)}
    blocks: list[str] = []

    for ref in skill_refs:
        ref_str = str(ref).strip()
        if not ref_str:
            continue
        stem = ref_str[:-3] if ref_str.endswith(".md") else ref_str
        if stem in discovered:
            sk = discovered[stem]
            blocks.append(f"### Skill: {sk.name}\n{sk.content}")
            continue
        p = Path(ref_str).expanduser()
        if not p.is_absolute():
            p = base / p
        if p.is_file():
            text = p.read_text(encoding="utf-8", errors="replace").strip()
            blocks.append(f"### Skill: {p.stem}\n{text}")

    if not blocks:
        return ""
    combined = "## Active Skills\n\n" + "\n\n".join(blocks)
    if len(combined) > MAX_SKILLS_CHARS:
        return combined[:MAX_SKILLS_CHARS] + "\n... [skills truncated]"
    return combined


def create_starter_skill(name: str, *, cwd: Path | None = None, global_scope: bool = False) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in name.strip().lower())
    target_dir = GLOBAL_SKILLS_DIR if global_scope else ((cwd or Path.cwd()).resolve() / PROJECT_SKILLS_REL)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{safe}.md"
    if not path.exists():
        path.write_text(
            f"# {safe.replace('_', ' ').title()}\n\n"
            "Describe the domain rules, metric definitions, or step-by-step conventions\n"
            "that Loam agents should always follow when this skill is enabled.\n",
            encoding="utf-8",
        )
    return path
