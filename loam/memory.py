from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import difflib
import json
import math
from pathlib import Path
import re
from typing import Any

GLOBAL_MEMORY_PATH = Path.home() / ".config" / "loam" / "memory.md"
PROJECT_MEMORY_REL = Path(".loam") / "memory.md"
MAX_MEMORY_CHARS = 8_000
ENTROPY_COMPACT_THRESHOLD = 0.65

_DATE_RE = re.compile(r"^-\s*\[(\d{4}-\d{2}-\d{2})\]\s*(.*)$")
_META_TOKEN_RE = re.compile(r"^\[(src|ttl|tags):([^\]]+)\]\s*")
_WORD_RE = re.compile(r"[a-z0-9_]+")
_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "use", "using", "used", "our", "your", "into", "when",
    "always", "should", "must", "can", "will", "all", "any", "but", "not",
}
_OVERRIDE_MARKERS = (
    "migrated",
    "instead",
    "no longer",
    "replaced",
    "override",
    "deprecated",
    "never ",
    "do not ",
    "don't ",
    "stop using",
    "switched from",
    "moved from",
)


@dataclass(frozen=True)
class MemoryEntry:
    date: str
    text: str
    source: str = "human"  # human | inferred
    ttl_days: int | None = None
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class MemoryHealth:
    total_entries: int
    expired_entries: int
    total_chars: int
    staleness: float
    redundancy: float
    contradiction_pressure: float
    budget_pressure: float
    entropy: float
    needs_compaction: bool


def project_memory_path(cwd: Path | None = None, namespace: str | None = None) -> Path:
    base = (cwd or Path.cwd()).resolve()
    if namespace and namespace.strip():
        safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in namespace.strip()).strip("_")
        if safe:
            return base / ".loam" / "memory" / f"{safe}.md"
    return base / PROJECT_MEMORY_REL


def _parse_date(date_str: str) -> date | None:
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        return None


def _tokenize(text: str) -> set[str]:
    return {
        tok
        for tok in _WORD_RE.findall(text.lower())
        if len(tok) > 2 and tok not in _STOPWORDS
    }


def parse_memory_entries(markdown: str) -> list[MemoryEntry]:
    """Parse git-diffable markdown bullets into structured MemoryEntry records."""
    entries: list[MemoryEntry] = []
    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        m = _DATE_RE.match(line)
        if m:
            entry_date, rest = m.group(1), m.group(2).strip()
        elif line.startswith("- ") or line.startswith("* "):
            entry_date, rest = today_str, line[2:].strip()
        else:
            continue

        source = "human"
        ttl_days: int | None = None
        tags: tuple[str, ...] = ()

        while True:
            mm = _META_TOKEN_RE.match(rest)
            if not mm:
                break
            key, val = mm.group(1), mm.group(2).strip()
            rest = rest[mm.end() :].strip()
            if key == "src" and val:
                source = val
            elif key == "ttl":
                digits = val.rstrip("dD").strip()
                if digits.isdigit():
                    ttl_days = int(digits)
            elif key == "tags" and val:
                tags = tuple(t.strip() for t in val.split(",") if t.strip())

        if rest:
            entries.append(
                MemoryEntry(
                    date=entry_date,
                    text=rest,
                    source=source,
                    ttl_days=ttl_days,
                    tags=tags,
                )
            )
    return entries


def format_memory_entry(entry: MemoryEntry) -> str:
    """Render a MemoryEntry back into a single git-diffable markdown bullet."""
    parts = [f"- [{entry.date}]"]
    if entry.source and entry.source != "human":
        parts.append(f"[src:{entry.source}]")
    if entry.ttl_days is not None:
        parts.append(f"[ttl:{entry.ttl_days}d]")
    if entry.tags:
        parts.append(f"[tags:{','.join(entry.tags)}]")
    parts.append(entry.text.strip())
    return " ".join(parts)


def is_expired(entry: MemoryEntry, *, today: date | None = None) -> bool:
    if entry.ttl_days is None:
        return False
    ref = today or datetime.now(timezone.utc).date()
    d = _parse_date(entry.date)
    if d is None:
        return False
    return (ref - d).days > entry.ttl_days


def compute_memory_entropy(
    markdown: str,
    *,
    today: date | None = None,
    threshold: float = ENTROPY_COMPACT_THRESHOLD,
) -> MemoryHealth:
    """Compute Memory Entropy H(M) in [0.0, 1.0] from staleness, redundancy, contradictions, and budget."""
    entries = parse_memory_entries(markdown)
    total_chars = len(markdown)
    n = len(entries)
    if n == 0:
        return MemoryHealth(
            total_entries=0,
            expired_entries=0,
            total_chars=total_chars,
            staleness=0.0,
            redundancy=0.0,
            contradiction_pressure=0.0,
            budget_pressure=round(min(1.0, total_chars / MAX_MEMORY_CHARS), 3),
            entropy=0.0,
            needs_compaction=False,
        )

    ref = today or datetime.now(timezone.utc).date()
    expired_count = 0
    stale_sum = 0.0
    for e in entries:
        if is_expired(e, today=ref):
            expired_count += 1
            stale_sum += 1.0
        else:
            d = _parse_date(e.date)
            if d is not None:
                age = max(0, (ref - d).days)
                # Entries older than 90 days gently accumulate staleness up to 1.0 at 365 days
                if age > 90:
                    stale_sum += min(1.0, (age - 90) / 275.0)
    staleness = min(1.0, stale_sum / n)

    token_sets = [_tokenize(e.text + " " + " ".join(e.tags)) for e in entries]
    redundant_flags = [False] * n
    contradiction_hits = 0
    pair_count = 0

    for i in range(n):
        ti = token_sets[i]
        if not ti:
            continue
        for j in range(i + 1, n):
            tj = token_sets[j]
            if not tj:
                continue
            pair_count += 1
            union = ti | tj
            inter = ti & tj
            jacc = len(inter) / len(union) if union else 0.0
            if jacc >= 0.45:
                redundant_flags[i] = True
                redundant_flags[j] = True
            if jacc >= 0.20:
                li = entries[i].text.lower()
                lj = entries[j].text.lower()
                has_override = any(m in li or m in lj for m in _OVERRIDE_MARKERS)
                if has_override:
                    contradiction_hits += 1

    redundancy = sum(1 for f in redundant_flags if f) / n
    contradiction_pressure = min(1.0, (contradiction_hits * 2.0) / max(1, n))
    budget_pressure = min(1.0, total_chars / MAX_MEMORY_CHARS)

    entropy = round(
        0.30 * staleness
        + 0.30 * redundancy
        + 0.20 * contradiction_pressure
        + 0.20 * budget_pressure,
        3,
    )
    return MemoryHealth(
        total_entries=n,
        expired_entries=expired_count,
        total_chars=total_chars,
        staleness=round(staleness, 3),
        redundancy=round(redundancy, 3),
        contradiction_pressure=round(contradiction_pressure, 3),
        budget_pressure=round(budget_pressure, 3),
        entropy=entropy,
        needs_compaction=entropy > threshold,
    )


def _select_top_k_entries(
    entries: list[MemoryEntry],
    query: str,
    *,
    top_k: int,
    today: date | None = None,
) -> list[MemoryEntry]:
    """BM25-inspired keyword + tag + recency Top-K retrieval preserving chronological order."""
    if len(entries) <= top_k:
        return entries
    q_tokens = _tokenize(query)
    if not q_tokens:
        return entries[-top_k:]

    ref = today or datetime.now(timezone.utc).date()
    doc_tokens = [_tokenize(e.text + " " + " ".join(e.tags)) for e in entries]
    n_docs = len(entries)

    # Inverse document frequency for query terms
    idf: dict[str, float] = {}
    for qt in q_tokens:
        df = sum(1 for dt in doc_tokens if qt in dt)
        idf[qt] = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)

    scored: list[tuple[float, int, MemoryEntry]] = []
    for idx, (entry, dt) in enumerate(zip(entries, doc_tokens)):
        score = 0.0
        tag_set = {t.lower() for t in entry.tags}
        for qt in q_tokens:
            if qt in dt:
                score += idf[qt]
            if qt in tag_set:
                score += 1.5
        d = _parse_date(entry.date)
        age_days = max(0, (ref - d).days) if d is not None else 30
        recency_bonus = 0.25 / (1.0 + age_days / 90.0)
        scored.append((score + recency_bonus, idx, entry))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    chosen_indices = sorted(item[1] for item in scored[:top_k])
    return [entries[i] for i in chosen_indices]


def _filter_markdown_section(
    raw_text: str,
    *,
    query: str = "",
    top_k: int | None = None,
    today: date | None = None,
) -> str:
    """Filter expired TTL entries and optionally apply Top-K retrieval to a markdown memory section."""
    entries = parse_memory_entries(raw_text)
    if not entries:
        return raw_text.strip()
    active = [e for e in entries if not is_expired(e, today=today)]
    if not active:
        return ""
    if query and top_k is not None and len(active) > top_k:
        active = _select_top_k_entries(active, query, top_k=top_k, today=today)
    return "\n".join(format_memory_entry(e) for e in active)


def load_memory(
    cwd: Path | None = None,
    *,
    extra_files: tuple[str, ...] = (),
    include_global: bool = True,
    namespace: str | None = None,
    query: str = "",
    top_k: int | None = None,
    today: date | None = None,
) -> str:
    """Load project memory (.loam/memory.md or .loam/memory/<ns>.md), global memory, and extra YAML files.

    Expired TTL entries are automatically excluded. When `query` is provided and entries exceed
    `top_k` (default 12 when `query` is non-empty), only the most relevant entries are injected.
    """
    base = (cwd or Path.cwd()).resolve()
    effective_k = top_k if top_k is not None else (12 if query.strip() else None)
    sections: list[str] = []

    if include_global and GLOBAL_MEMORY_PATH.is_file():
        raw = GLOBAL_MEMORY_PATH.read_text(encoding="utf-8", errors="replace").strip()
        text = _filter_markdown_section(raw, query=query, top_k=effective_k, today=today)
        if text:
            sections.append(f"### Global Memory\n{text}")

    proj = project_memory_path(base, namespace=namespace)
    if proj.is_file():
        raw = proj.read_text(encoding="utf-8", errors="replace").strip()
        text = _filter_markdown_section(raw, query=query, top_k=effective_k, today=today)
        if text:
            rel_label = proj.relative_to(base).as_posix() if proj.is_relative_to(base) else proj.name
            sections.append(f"### Project Memory ({rel_label})\n{text}")

    for rel in extra_files:
        p = Path(rel).expanduser()
        if not p.is_absolute():
            p = base / p
        if p.is_file():
            raw = p.read_text(encoding="utf-8", errors="replace").strip()
            text = _filter_markdown_section(raw, query=query, top_k=effective_k, today=today)
            if text:
                sections.append(f"### Memory ({rel})\n{text}")

    if not sections:
        return ""
    header = "## Persistent Memory\n\n"
    body = "\n\n".join(sections)
    combined = header + body
    if len(combined) > MAX_MEMORY_CHARS:
        notice = "... [older memory truncated]\n\n"
        budget = max(0, MAX_MEMORY_CHARS - len(header) - len(notice))
        tail = body[-budget:] if budget > 0 else ""
        nl = tail.find("\n")
        if nl != -1 and nl < len(tail) - 1:
            tail = tail[nl + 1 :]
        return header + notice + tail
    return combined


def append_memory(
    note: str,
    *,
    cwd: Path | None = None,
    global_scope: bool = False,
    namespace: str | None = None,
    source: str = "human",
    ttl_days: int | None = None,
    tags: tuple[str, ...] | list[str] = (),
) -> Path:
    """Append a timestamped, git-diffable bullet entry to project, namespaced, or global memory.md."""
    target = GLOBAL_MEMORY_PATH if global_scope else project_memory_path(cwd, namespace=namespace)
    target.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    entry = MemoryEntry(
        date=ts,
        text=note.strip(),
        source=source,
        ttl_days=ttl_days,
        tags=tuple(t.strip() for t in tags if t.strip()),
    )
    line = format_memory_entry(entry) + "\n"
    if not target.exists():
        header = "# Loam Memory\n\n"
        target.write_text(header + line, encoding="utf-8")
    else:
        with target.open("a", encoding="utf-8") as fh:
            fh.write(line)
    return target


def clear_memory(
    *,
    cwd: Path | None = None,
    global_scope: bool = False,
    namespace: str | None = None,
) -> bool:
    target = GLOBAL_MEMORY_PATH if global_scope else project_memory_path(cwd, namespace=namespace)
    if target.exists():
        target.unlink()
        return True
    return False


def _render_memory_file(entries: list[MemoryEntry]) -> str:
    body = "\n".join(format_memory_entry(e) for e in entries)
    return f"# Loam Memory\n\n{body}\n" if body else "# Loam Memory\n\n"


def prune_memory(
    *,
    cwd: Path | None = None,
    global_scope: bool = False,
    namespace: str | None = None,
    today: date | None = None,
    dry_run: bool = False,
) -> tuple[int, int, str]:
    """Deterministically drop expired TTL entries and exact-text duplicates (keeping newest)."""
    target = GLOBAL_MEMORY_PATH if global_scope else project_memory_path(cwd, namespace=namespace)
    if not target.is_file():
        return 0, 0, ""

    old_text = target.read_text(encoding="utf-8", errors="replace")
    entries = parse_memory_entries(old_text)
    seen_texts: set[str] = set()
    kept_rev: list[MemoryEntry] = []

    for e in reversed(entries):
        if is_expired(e, today=today):
            continue
        norm = " ".join(e.text.lower().split())
        if norm in seen_texts:
            continue
        seen_texts.add(norm)
        kept_rev.append(e)

    kept = list(reversed(kept_rev))
    removed = len(entries) - len(kept)
    new_text = _render_memory_file(kept)
    diff = "".join(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a/{target.name}",
            tofile=f"b/{target.name}",
        )
    )
    if not dry_run and removed > 0:
        target.write_text(new_text, encoding="utf-8")
    return removed, len(kept), diff


def compact_memory(
    *,
    model: str,
    cwd: Path | None = None,
    global_scope: bool = False,
    namespace: str | None = None,
    today: date | None = None,
    dry_run: bool = False,
) -> tuple[MemoryHealth, MemoryHealth, str]:
    """Run an LLM consolidation pass to merge duplicates, resolve contradictions, and drop expired notes."""
    from loam.harness import Harness

    target = GLOBAL_MEMORY_PATH if global_scope else project_memory_path(cwd, namespace=namespace)
    if not target.is_file():
        empty = compute_memory_entropy("", today=today)
        return empty, empty, ""

    old_text = target.read_text(encoding="utf-8", errors="replace")
    before = compute_memory_entropy(old_text, today=today)
    active = [e for e in parse_memory_entries(old_text) if not is_expired(e, today=today)]
    if not active:
        new_text = "# Loam Memory\n\n"
        diff = "".join(
            difflib.unified_diff(
                old_text.splitlines(keepends=True),
                new_text.splitlines(keepends=True),
                fromfile=f"a/{target.name}",
                tofile=f"b/{target.name}",
            )
        )
        if not dry_run:
            target.write_text(new_text, encoding="utf-8")
        return before, compute_memory_entropy(new_text, today=today), diff

    active_md = "\n".join(format_memory_entry(e) for e in active)
    compactor = Harness(
        model=model,
        system_prompt=(
            "You are a memory consolidation engine. Given dated markdown memory bullets, "
            "merge redundant bullets, delete outdated/superseded facts in favor of newer dates, "
            "and preserve any [src:...], [ttl:...], and [tags:...] metadata where still relevant. "
            "Output ONLY clean `- [YYYY-MM-DD] ...` markdown bullets — no commentary or code fences."
        ),
        tools=None,
        max_steps=1,
    )
    reply = compactor.send(f"Consolidate these memory entries:\n\n{active_md}", stream=False)
    compacted_entries = parse_memory_entries(reply)
    if not compacted_entries:
        # Safety fallback: never wipe memory if the model returned unparseable output
        return before, before, ""

    new_text = _render_memory_file(compacted_entries)
    after = compute_memory_entropy(new_text, today=today)
    diff = "".join(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a/{target.name}",
            tofile=f"b/{target.name}",
        )
    )
    if not dry_run:
        target.write_text(new_text, encoding="utf-8")
    return before, after, diff


def propose_lessons_from_run(
    run_dir: Path,
    *,
    model: str,
    max_lessons: int = 3,
) -> list[MemoryEntry]:
    """Scan a finished run's trace.jsonl and propose durable lessons (never auto-writes)."""
    from loam.harness import Harness

    resolved = run_dir.expanduser().resolve()
    trace_path = resolved / "trace.jsonl" if resolved.is_dir() else resolved
    if not trace_path.is_file():
        raise FileNotFoundError(f"trace.jsonl not found in {resolved}")

    summary_lines: list[str] = []
    for line in trace_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        etype = ev.get("event")
        if etype in {"run_start", "gate", "stage_end", "run_end"}:
            summary_lines.append(f"{etype}: {json.dumps({k: v for k, v in ev.items() if k not in {'ts', 'event'}})[:300]}")
        elif etype == "agent_end":
            reply = str(ev.get("reply") or "")[:300]
            summary_lines.append(f"agent_end ({ev.get('agent')}): {reply}")

    context = "\n".join(summary_lines)[:6000]
    reflector = Harness(
        model=model,
        system_prompt=(
            "You extract durable, reusable engineering or workflow lessons from an agent run trace. "
            f"Return ONLY a JSON array of at most {max_lessons} objects with keys: "
            '`"text"` (concise 1-sentence rule), `"tags"` (list of 1-3 short tags), and `"ttl_days"` (integer, e.g. 60). '
            "Ignore one-off task details; return [] if there are no durable lessons."
        ),
        tools=None,
        max_steps=1,
    )
    raw = reflector.send(f"Extract durable lessons from this Loam run trace:\n\n{context}", stream=False).strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw).strip()

    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    out: list[MemoryEntry] = []
    for item in items[:max_lessons]:
        if not isinstance(item, dict) or not str(item.get("text") or "").strip():
            continue
        raw_tags = item.get("tags") or []
        tags = tuple(str(t).strip() for t in raw_tags if str(t).strip()) if isinstance(raw_tags, list) else ()
        ttl_raw = item.get("ttl_days", 60)
        ttl_days = int(ttl_raw) if isinstance(ttl_raw, (int, float)) and int(ttl_raw) > 0 else 60
        out.append(
            MemoryEntry(
                date=today_str,
                text=str(item["text"]).strip(),
                source="inferred",
                ttl_days=ttl_days,
                tags=tags,
            )
        )
    return out
