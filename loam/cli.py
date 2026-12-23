from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

from dotenv import load_dotenv

from loam.config import (
    WorkflowConfig,
    list_builtin_presets,
    list_local_workflows,
    load_workflow,
    resolve_default_model,
    resolve_workflow_path,
    save_user_config,
    load_user_config,
)
from loam.engine import RECEIPT_FILENAME, WorkflowEngine, read_run_state, verify_receipt
from loam.evals import format_eval_report, load_eval_suite, run_eval_suite
from loam.replay import format_replay_report, run_stage_replay
from loam.harness import Harness
from loam.memory import (
    GLOBAL_MEMORY_PATH,
    append_memory,
    clear_memory,
    compact_memory,
    compute_memory_entropy,
    format_memory_entry,
    load_memory,
    project_memory_path,
    propose_lessons_from_run,
    prune_memory,
)
from loam.skills import create_starter_skill, discover_skills, load_skills_block
from loam.tools import create_default_tools, create_spawn_subagent_tool, preview_tool_diff
from loam.ui import (
    ANSI_BOLD,
    ANSI_DIM,
    ANSI_RESET,
    ThinkingSpinner,
    colorize_diff,
    render_terrain_banner,
    use_color,
)

STARTER_YAML_TEMPLATE = """\
name: {name}
description: Custom Loam multi-agent workflow
category: custom
workspace: cwd
strict_workspace: true

agents:
  worker:
    role: Lead Worker
    max_steps: 12
    tools: [list_files, glob_files, grep_files, read_file, write_file, edit_file, run_command]
    prompt: |
      You are a focused, pragmatic specialist completing the user's task cleanly in the workspace.

  reviewer:
    role: Reviewer
    max_steps: 8
    tools: [list_files, glob_files, grep_files, read_file]
    prompt: |
      Audit the work for correctness and edge cases.
      End with APPROVED on its own line if clean; otherwise list exact fixes.

stages:
  - id: build
    type: single
    agent: worker
    prompt: |
      Complete the following task:
      {{task}}

  - id: review
    type: parallel_review
    agents: [reviewer]
    fixer_agent: worker
    approve_marker: APPROVED
    max_rounds: 2
    prompt: |
      Review the changes for task: {{task}}

      {{git_diff}}
"""


def _format_args(tool_args: dict[str, Any]) -> str:
    compact = json.dumps(tool_args, ensure_ascii=False)
    return compact if len(compact) <= 90 else compact[:87] + "..."


def _parse_agent_models(pairs: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in pairs or []:
        if "=" not in item:
            raise ValueError(f"Invalid --agent-model '{item}' (expected format: agent_id=model_name)")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def _cmd_list() -> int:
    color = use_color(sys.stdout)
    bold = ANSI_BOLD if color else ""
    dim = ANSI_DIM if color else ""
    reset = ANSI_RESET if color else ""

    print(f"{bold}Built-in Loam Presets{reset}")
    for path in list_builtin_presets():
        wf = load_workflow(path)
        print(f"  {bold}{wf.name:12s}{reset} {dim}[{wf.category:13s}]{reset} {wf.description}")

    local = list_local_workflows()
    if local:
        print(f"\n{bold}Local Workflows (.loam/){reset}")
        for path in local:
            wf = load_workflow(path)
            print(f"  {bold}{wf.name:12s}{reset} {dim}[{wf.category:13s}]{reset} {wf.description}")
    return 0


def _cmd_init(target: Path) -> int:
    if target.exists():
        print(f"Error: {target} already exists.", file=sys.stderr)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    name = target.stem
    target.write_text(STARTER_YAML_TEMPLATE.format(name=name), encoding="utf-8")
    print(f"Created starter workflow: {target}")
    print(f"Run it with:\n  loam run {target} \"your task here\"")
    return 0


def _summarize_trace_file(trace_path: Path) -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    for line in trace_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    if not events:
        return {
            "path": trace_path,
            "workflow": "?",
            "approved": None,
            "stages": 0,
            "tools": 0,
            "gates": 0,
            "llm_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "duration_ms": 0.0,
            "events": [],
        }
    start = next((e for e in events if e.get("event") in {"run_start", "run_resume"}), {})
    end = next((e for e in reversed(events) if e.get("event") == "run_end"), {})
    llm_events = [e for e in events if e.get("event") == "llm_call"]
    prompt_tokens = sum(int(e.get("prompt_tokens") or 0) for e in llm_events)
    completion_tokens = sum(int(e.get("completion_tokens") or 0) for e in llm_events)
    total_tokens = sum(int(e.get("total_tokens") or 0) for e in llm_events)
    cost_usd = round(sum(float(e.get("cost_usd") or 0.0) for e in llm_events), 8)
    duration_ms = float(end.get("duration_ms") or 0.0)
    return {
        "path": trace_path,
        "workflow": start.get("workflow", trace_path.parent.name),
        "task": start.get("task", ""),
        "ts": str(start.get("ts", ""))[:19].replace("T", " "),
        "approved": end.get("approved"),
        "stages": sum(1 for e in events if e.get("event") == "stage_start"),
        "tools": sum(1 for e in events if e.get("event") == "tool_call"),
        "gates": sum(1 for e in events if e.get("event") == "gate"),
        "llm_calls": len(llm_events),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cost_usd": cost_usd,
        "duration_ms": duration_ms,
        "events": events,
    }


def _cmd_verify(rest: list[str]) -> int:
    if not rest:
        print("Usage: loam verify <run_dir_or_receipt.json>", file=sys.stderr)
        return 2
    target = Path(rest[0]).expanduser().resolve()
    if target.is_dir():
        if (target / RECEIPT_FILENAME).is_file():
            target = target / RECEIPT_FILENAME
        elif (target / ".loam" / RECEIPT_FILENAME).is_file():
            target = target / ".loam" / RECEIPT_FILENAME
    ok, errors = verify_receipt(target)
    if ok:
        data = json.loads(target.read_text(encoding="utf-8"))
        sha = str(data.get("receipt_sha256") or "")[:16]
        outputs = data.get("outputs") or {}
        print(f"VERIFIED: {target}")
        print(f"  receipt_sha256: {sha}... | outputs checked: {len(outputs)} | approved: {data.get('approved')}")
        return 0
    print(f"FAILED VERIFICATION: {target}", file=sys.stderr)
    for err in errors:
        print(f"  - {err}", file=sys.stderr)
    return 1


def _cmd_replay(
    rest: list[str],
    *,
    from_stage: str | None,
    models_raw: str,
    target_agent: str | None,
    agent_models: list[str],
    extra_skills: tuple[str, ...],
    out_json: Path | None,
) -> int:
    if not rest or not from_stage or not models_raw.strip():
        print(
            "Usage: loam replay <run_dir> --from <stage> --models m1,m2,m3 [--agent ID] [--out FILE]",
            file=sys.stderr,
        )
        return 2
    run_dir = Path(rest[0]).expanduser().resolve()
    workflow_ref = rest[1] if len(rest) > 1 else None
    models = [m.strip() for m in models_raw.split(",") if m.strip()]
    try:
        base_overrides = _parse_agent_models(agent_models)
        report = run_stage_replay(
            run_dir,
            from_stage=from_stage,
            models=models,
            workflow_ref=workflow_ref,
            target_agent=target_agent,
            base_overrides=base_overrides,
            extra_skills=extra_skills,
            out_json=out_json,
            on_model_start=lambda m, i, n: print(f"  [{i}/{n}] Racing {m} from '{from_stage}'...", flush=True),
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    print("\n" + format_replay_report(report))
    if out_json is not None:
        print(f"\nSaved replay report to {out_json}")
    return 0 if any(c.approved for c in report.contestants) else 1


def _cmd_eval(
    rest: list[str],
    *,
    model: str | None,
    agent_models: list[str],
    extra_skills: tuple[str, ...],
    out_path: Path | None,
) -> int:
    if not rest:
        print("Usage: loam eval <eval.yaml | evals/> [--model MODEL] [--agent-model k=v] [--out FILE]", file=sys.stderr)
        return 2
    target = Path(rest[0]).expanduser().resolve()
    if target.is_dir():
        suite_paths = sorted([*target.glob("*.yaml"), *target.glob("*.yml")])
    elif target.is_file():
        suite_paths = [target]
    else:
        print(f"Error: eval suite not found: {target}", file=sys.stderr)
        return 2

    if not suite_paths:
        print(f"Error: no *.yaml eval files found in {target}", file=sys.stderr)
        return 2

    resolved_model = resolve_default_model(model)
    if not resolved_model:
        print(
            "Error: no model specified for eval. Pass --model or set LOAM_MODEL / LITELLM_MODEL.",
            file=sys.stderr,
        )
        return 2

    try:
        model_overrides = _parse_agent_models(agent_models)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    all_passed = True
    for spath in suite_paths:
        suite = load_eval_suite(spath)
        print(f"\nRunning eval suite '{suite.name}' ({len(suite.cases)} case(s))...", flush=True)
        report = run_eval_suite(
            suite,
            default_model=resolved_model,
            model_overrides=model_overrides,
            extra_skills=extra_skills,
            out_path=out_path if len(suite_paths) == 1 else None,
            on_case_start=lambda c, i, n: print(f"  [{i}/{n}] {c.id}...", flush=True),
        )
        print("\n" + format_eval_report(report))
        if report.passed_count < report.total_count:
            all_passed = False

    if out_path is not None and len(suite_paths) == 1:
        print(f"\nSaved eval report to {out_path}")
    return 0 if all_passed else 1


def _cmd_logs(rest: list[str]) -> int:
    cwd = Path.cwd().resolve()
    if rest and rest[0] == "--verify":
        return _cmd_verify(rest[1:])
    if rest:
        target = Path(rest[0]).expanduser()
        if target.is_dir():
            target = target / "trace.jsonl"
        if not target.is_file():
            print(f"Error: trace file not found: {target}", file=sys.stderr)
            return 1
        info = _summarize_trace_file(target)
        print(f"Trace: {target}")
        dur_s = f"{info['duration_ms'] / 1000.0:.2f}s" if info["duration_ms"] else "n/a"
        print(
            f"Workflow: {info['workflow']} | Stages: {info['stages']} | LLM calls: {info['llm_calls']} | "
            f"Tool calls: {info['tools']} | Approved: {info['approved']}"
        )
        print(
            f"Tokens: {info['total_tokens']:,} (in={info['prompt_tokens']:,}, out={info['completion_tokens']:,}) | "
            f"Cost: ${info['cost_usd']:.6f} | Duration: {dur_s}"
        )
        receipt_candidate = target.parent / RECEIPT_FILENAME
        if receipt_candidate.is_file():
            ok, errs = verify_receipt(receipt_candidate)
            if ok:
                rdata = json.loads(receipt_candidate.read_text(encoding="utf-8"))
                print(f"Receipt: VERIFIED (sha256:{str(rdata.get('receipt_sha256', ''))[:16]}...)")
            else:
                print(f"Receipt: FAILED ({'; '.join(errs)})")
        print()
        for ev in info["events"]:
            ts = str(ev.get("ts", ""))[11:19]
            kind = ev.get("event", "")
            detail = {
                k: v
                for k, v in ev.items()
                if k not in {"ts", "event", "prompt", "reply", "output"}
            }
            compact = json.dumps(detail, ensure_ascii=False)
            if len(compact) > 110:
                compact = compact[:107] + "..."
            print(f"  {ts}  {kind:16s} {compact}")
        return 0

    candidates: list[Path] = []
    local_trace = cwd / ".loam" / "trace.jsonl"
    if local_trace.is_file():
        candidates.append(local_trace)
    runs_dir = cwd / "runs"
    if runs_dir.is_dir():
        candidates.extend(sorted(runs_dir.glob("*/trace.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True))
    if not candidates:
        print("No trace.jsonl logs found yet (run any Loam workflow first).")
        return 0

    print("Recent Loam Runs (pass a path to `loam logs <path>` for full audit timeline):\n")
    for p in candidates[:15]:
        info = _summarize_trace_file(p)
        status = "OK" if info["approved"] is True else ("WARN" if info["approved"] is False else "INCOMPLETE")
        rel = p.relative_to(cwd).as_posix() if p.is_relative_to(cwd) else str(p)
        cost_str = f"${info['cost_usd']:.4f}" if info["cost_usd"] else "$0.0000"
        print(
            f"  [{status:10s}] {info['workflow']:12s} stages={info['stages']} tools={info['tools']:2d} "
            f"tok={info['total_tokens']:6d} cost={cost_str}  {info['ts']}  {rel}"
        )
    return 0


def _cmd_memory(
    rest: list[str],
    *,
    model: str | None = None,
    auto_approve: bool = False,
    ttl_days: int | None = None,
    tags_raw: str = "",
    global_scope: bool = False,
    namespace: str | None = None,
) -> int:
    cwd = Path.cwd().resolve()
    action = rest[0].lower() if rest else "show"
    target = GLOBAL_MEMORY_PATH if global_scope else project_memory_path(cwd, namespace=namespace)

    if action == "show":
        mem = load_memory(cwd, namespace=namespace)
        print(mem if mem else '(no memory saved yet — add one with `loam memory add "prefer pytest"`)')
        return 0

    if action == "add":
        note = " ".join(rest[1:]).strip()
        if not note:
            print('Usage: loam memory add "your note here" [--ttl DAYS] [--tags a,b] [--namespace NS] [--global]', file=sys.stderr)
            return 2
        tags = tuple(t.strip() for t in tags_raw.split(",") if t.strip()) if tags_raw else ()
        path = append_memory(
            note,
            cwd=cwd,
            global_scope=global_scope,
            namespace=namespace,
            ttl_days=ttl_days,
            tags=tags,
        )
        print(f"Saved memory note to {path}")
        return 0

    if action == "status":
        if not target.is_file():
            print(f"No memory file at {target} (H(M) = 0.000 — clean).")
            return 0
        raw = target.read_text(encoding="utf-8", errors="replace")
        h = compute_memory_entropy(raw)
        verdict = "COMPACT RECOMMENDED (H(M) > 0.65)" if h.needs_compaction else "HEALTHY"
        print(f"Memory: {target}")
        print(f"Status: {verdict}")
        print(
            f"  H(M) Entropy:  {h.entropy:.3f}  "
            f"(staleness={h.staleness:.2f}, redundancy={h.redundancy:.2f}, "
            f"contradiction={h.contradiction_pressure:.2f}, budget={h.budget_pressure:.2f})"
        )
        print(f"  Entries:       {h.total_entries} total, {h.expired_entries} expired | Size: {h.total_chars:,} chars")
        if h.needs_compaction:
            print("\nRun `loam memory compact` (or `loam memory prune`) to clean up.")
        return 0

    if action == "prune":
        removed, kept, diff = prune_memory(cwd=cwd, global_scope=global_scope, namespace=namespace)
        if removed == 0:
            print(f"Memory is already clean ({kept} active entries, 0 expired/duplicates).")
            return 0
        print(f"Pruned {removed} expired/duplicate entry(ies); {kept} kept in {target}.")
        if diff:
            print(colorize_diff(diff))
        return 0

    if action == "compact":
        resolved_model = resolve_default_model(model)
        if not resolved_model:
            print("Error: no model specified for compaction. Pass --model or set LOAM_MODEL.", file=sys.stderr)
            return 2
        before, after, diff = compact_memory(
            model=resolved_model,
            cwd=cwd,
            global_scope=global_scope,
            namespace=namespace,
            dry_run=not auto_approve,
        )
        if not diff:
            print(f"No changes suggested (H(M)={before.entropy:.3f}, {before.total_entries} entries).")
            return 0
        print(f"Proposed compaction: H(M) {before.entropy:.3f} -> {after.entropy:.3f} ({before.total_entries} -> {after.total_entries} entries)\n")
        print(colorize_diff(diff))
        if not auto_approve:
            if not sys.stdin.isatty():
                print("Non-interactive mode: pass -y to apply compaction.", file=sys.stderr)
                return 1
            try:
                ans = input(f"Apply compaction to {target}? [y/N]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                return 130
            if ans not in {"y", "yes"}:
                print("Compaction cancelled.")
                return 0
            compact_memory(
                model=resolved_model,
                cwd=cwd,
                global_scope=global_scope,
                namespace=namespace,
                dry_run=False,
            )
        print(f"Compacted {target} (H(M): {before.entropy:.3f} -> {after.entropy:.3f}).")
        return 0

    if action == "reflect":
        if len(rest) < 2:
            print("Usage: loam memory reflect <run_dir> [--model MODEL] [-y]", file=sys.stderr)
            return 2
        resolved_model = resolve_default_model(model)
        if not resolved_model:
            print("Error: no model specified for reflection. Pass --model or set LOAM_MODEL.", file=sys.stderr)
            return 2
        try:
            lessons = propose_lessons_from_run(Path(rest[1]), model=resolved_model)
        except Exception as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1
        if not lessons:
            print("No durable lessons proposed from that run.")
            return 0
        saved = 0
        for lesson in lessons:
            formatted = format_memory_entry(lesson)
            if auto_approve:
                append_memory(
                    lesson.text,
                    cwd=cwd,
                    global_scope=global_scope,
                    namespace=namespace,
                    source=lesson.source,
                    ttl_days=lesson.ttl_days,
                    tags=lesson.tags,
                )
                print(f"Saved: {formatted}")
                saved += 1
            else:
                print(f"\nProposed lesson:\n  {formatted}")
                if not sys.stdin.isatty():
                    continue
                try:
                    ans = input("Save to memory? [y/N]: ").strip().lower()
                except (EOFError, KeyboardInterrupt):
                    break
                if ans in {"y", "yes"}:
                    append_memory(
                        lesson.text,
                        cwd=cwd,
                        global_scope=global_scope,
                        namespace=namespace,
                        source=lesson.source,
                        ttl_days=lesson.ttl_days,
                        tags=lesson.tags,
                    )
                    saved += 1
        print(f"\nSaved {saved}/{len(lessons)} proposed lesson(s) to {target}.")
        return 0

    if action == "clear":
        removed = clear_memory(cwd=cwd, global_scope=global_scope, namespace=namespace)
        print("Cleared memory." if removed else "No memory file found.")
        return 0

    print(
        "Usage: loam memory [show | status | add <note> | prune | compact | reflect <run_dir> | clear]",
        file=sys.stderr,
    )
    return 2


def _cmd_skills(rest: list[str]) -> int:
    cwd = Path.cwd().resolve()
    action = rest[0].lower() if rest else "list"
    if action == "init":
        name = rest[1] if len(rest) > 1 else "domain_rules"
        path = create_starter_skill(name, cwd=cwd)
        print(f"Created starter skill: {path}")
        print(f"Enable it via `loam setup` or pass `--skill {path.stem}` on any run.")
        return 0
    if action == "list":
        skills = discover_skills(cwd)
        enabled = set(load_user_config().get("skills") or ())
        if not skills:
            print("No skills found in .loam/skills/ or ~/.config/loam/skills/.")
            print("Create one with: loam skills init my_skill")
            return 0
        print("Available Loam Skills:")
        for sk in skills:
            mark = "*" if sk.name in enabled else " "
            print(f"  [{mark}] {sk.name:18s} ({sk.scope:7s}) {sk.summary}")
        print("\n(* = enabled by default via `loam setup`)")
        return 0
    print("Usage: loam skills [list | init <name>]", file=sys.stderr)
    return 2


POPULAR_MODELS: list[tuple[str, str]] = [
    ("openrouter/qwen/qwen3-coder", "Qwen3-Coder 480B MoE (open weights)"),
    ("openrouter/qwen/qwen3-coder-next", "Qwen3-Coder-Next 80B MoE (fast open weights)"),
    ("openrouter/deepseek/deepseek-v3.2", "DeepSeek V3.2 (open weights)"),
    ("openrouter/z-ai/glm-5.1", "GLM-5.1 (open weights)"),
    ("openrouter/anthropic/claude-sonnet-4", "Claude Sonnet 4"),
    ("openrouter/openai/gpt-5-mini", "GPT-5 Mini"),
    ("ollama/qwen3-coder:30b", "Local Ollama (Mac)"),
]


def _search_openrouter_models(query: str, limit: int = 15) -> list[dict[str, Any]]:
    """Query OpenRouter's public model catalog and return top substring matches."""
    url = "https://openrouter.ai/api/v1/models"
    payload: dict[str, Any]
    try:
        import httpx

        resp = httpx.get(url, timeout=8.0)
        resp.raise_for_status()
        payload = resp.json()
    except Exception:
        import urllib.request

        with urllib.request.urlopen(url, timeout=8) as r:
            payload = json.loads(r.read().decode("utf-8"))

    tokens = [tok for tok in query.lower().split() if tok]
    matches: list[dict[str, Any]] = []
    for item in payload.get("data", []):
        mid = str(item.get("id") or "")
        name = str(item.get("name") or "")
        haystack = f"{mid} {name}".lower()
        if all(tok in haystack for tok in tokens):
            pricing = item.get("pricing") or {}
            try:
                in_m = float(pricing.get("prompt") or 0) * 1_000_000
                out_m = float(pricing.get("completion") or 0) * 1_000_000
                price_str = f"${in_m:.2f}/${out_m:.2f}/1M"
            except (TypeError, ValueError):
                price_str = ""
            ctx = item.get("context_length")
            ctx_str = f"{int(ctx) // 1000}k" if isinstance(ctx, int) and ctx >= 1000 else ""
            matches.append(
                {
                    "id": f"openrouter/{mid}",
                    "ctx": ctx_str,
                    "price": price_str,
                }
            )
    matches.sort(key=lambda m: (len(m["id"]), m["id"]))
    return matches[:limit]


def _pick_model_interactive(current_model: str, query: str | None = None) -> str | None:
    """Interactive numbered model picker / live OpenRouter searcher."""
    if query is not None:
        print(f"Searching OpenRouter models for '{query}'...")
        try:
            results = _search_openrouter_models(query)
        except Exception as exc:
            print(f"Model search failed: {exc}", file=sys.stderr)
            return None
        if not results:
            print(f"No OpenRouter models matched '{query}'.")
            return None
        for i, m in enumerate(results, start=1):
            meta = "  ".join(p for p in (m["ctx"], m["price"]) if p)
            suffix = f"  ({meta})" if meta else ""
            print(f"  {i:2d}. {m['id']}{suffix}")
        try:
            choice = input(f"Pick 1-{len(results)} (or Enter to cancel): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if choice.isdigit() and 1 <= int(choice) <= len(results):
            return results[int(choice) - 1]["id"]
        return None

    print(f"Current model: {current_model}")
    for i, (mid, desc) in enumerate(POPULAR_MODELS, start=1):
        mark = "*" if mid == current_model else " "
        print(f"  {i}. [{mark}] {mid:42s} {desc}")
    try:
        choice = input(
            f"Pick 1-{len(POPULAR_MODELS)}, type a search term (e.g. 'qwen'), "
            "a full model ID, or Enter to keep: "
        ).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None
    if not choice:
        return None
    if choice.isdigit() and 1 <= int(choice) <= len(POPULAR_MODELS):
        return POPULAR_MODELS[int(choice) - 1][0]
    if "/" not in choice:
        return _pick_model_interactive(current_model, query=choice)
    return choice


def _cmd_setup() -> int:
    cwd = Path.cwd().resolve()
    cfg = load_user_config()
    print("Loam Interactive Setup\n")
    presets = [m for m, _ in POPULAR_MODELS]
    current_model = cfg.get("default_model") or presets[0]
    print(f"1) Default Model (current: {current_model})")
    for i, (m, desc) in enumerate(POPULAR_MODELS, start=1):
        print(f"   {i}. {m:42s} {desc}")
    choice = input(
        f"Pick 1-{len(presets)}, type a custom LiteLLM model, or press Enter to keep current: "
    ).strip()
    if choice.isdigit() and 1 <= int(choice) <= len(presets):
        cfg["default_model"] = presets[int(choice) - 1]
    elif choice:
        cfg["default_model"] = choice
    else:
        cfg["default_model"] = current_model

    skills = discover_skills(cwd)
    if skills:
        cur_skills = list(cfg.get("skills") or [])
        print("\n2) Available Skills (comma-separated names to enable by default, or Enter to keep):")
        for sk in skills:
            mark = "on" if sk.name in cur_skills else "off"
            print(f"   - {sk.name} [{mark}]: {sk.summary}")
        raw_sk = input("Skills (e.g. 'revenue_rules, python_style', or 'none'): ").strip()
        if raw_sk.lower() == "none":
            cfg["skills"] = []
        elif raw_sk:
            cfg["skills"] = [s.strip() for s in raw_sk.split(",") if s.strip()]
    else:
        print("\n2) Skills: none found yet (create one anytime with `loam skills init <name>`).")

    save_user_config(cfg)
    print(f"\nSaved config: default_model={cfg['default_model']}, skills={cfg.get('skills', [])}")
    return 0


def _run_interactive_repl(
    workflow: WorkflowConfig,
    *,
    model: str,
    model_overrides: dict[str, str],
    extra_skills: tuple[str, ...],
    test_cmd: str,
    stream: bool,
    auto_approve: bool,
) -> int:
    cwd = Path.cwd().resolve()
    agent_id = workflow.interactive_agent or next(iter(workflow.agents))
    acfg = workflow.agents[agent_id]
    active_model = model_overrides.get(agent_id) or acfg.model or model

    def _compose_repl_prompt() -> str:
        parts = [acfg.prompt]
        user_skills = tuple(load_user_config().get("skills") or ())
        sk_block = load_skills_block(list(dict.fromkeys([*user_skills, *workflow.skills, *extra_skills, *acfg.skills])), cwd=cwd)
        if sk_block:
            parts.append(sk_block)
        if workflow.memory_enabled:
            mem = load_memory(cwd, extra_files=workflow.memory_files)
            if mem:
                parts.append(mem)
        return "\n\n".join(parts)

    def _build_repl_harness(m: str) -> Harness:
        tools = create_default_tools(cwd, strict_workspace=workflow.strict_workspace).subset(acfg.tools)
        if "spawn_subagent" in acfg.tools:
            tools.register(create_spawn_subagent_tool(cwd, model=m, strict_workspace=workflow.strict_workspace))
        return Harness(model=m, system_prompt=_compose_repl_prompt(), tools=tools, max_steps=acfg.max_steps)

    harness = _build_repl_harness(active_model)
    approve_all = auto_approve
    current_test_cmd = test_cmd

    print(
        render_terrain_banner(
            workflow.name,
            active_model,
            str(cwd),
            color=use_color(sys.stdout),
        )
    )

    def confirm_tool(name: str, args: dict[str, Any]) -> bool:
        nonlocal approve_all
        if approve_all:
            return True
        if name in {"write_file", "edit_file"}:
            diff = preview_tool_diff(cwd, name, args, strict_workspace=workflow.strict_workspace)
            if diff:
                print("\n" + colorize_diff(diff, enabled=use_color(sys.stdout)))
        elif name == "run_command":
            print(f"\n[command] {args.get('command', '')}")
        try:
            ans = input(f"Allow {name}? [y/N/a(ll)]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        if ans in {"a", "all"}:
            approve_all = True
            return True
        return ans in {"y", "yes"}

    while True:
        try:
            line = input(f"{workflow.name}> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        if line.lower() in {"/exit", "/quit", "exit", "quit"}:
            return 0
        if line == "/help":
            print(
                "Commands:\n"
                "  /crew <task>          Run full multi-stage workflow (code -> tests -> review/security)\n"
                "  /review               Run Nightshade read-only security + code audit on current git diff\n"
                "  /remember <note>      Save a persistent note into .loam/memory.md\n"
                "  /test <cmd>           Set deterministic test command for /crew\n"
                "  /model                Show current model & pick from popular models\n"
                "  /model search <q>     Search OpenRouter models live and pick by number\n"
                "  /model <name>         Switch directly to an exact LiteLLM model ID\n"
                "  /tools                List active tools\n"
                "  /clear                Reset conversation history\n"
                "  /exit (or exit)       Quit (Ctrl+D / Ctrl+C also works)"
            )
            continue
        if line.startswith("/remember "):
            note = line[10:].strip()
            if note:
                p = append_memory(note, cwd=cwd)
                harness.system_prompt = _compose_repl_prompt()
                if harness.messages and harness.messages[0].get("role") == "system":
                    harness.messages[0]["content"] = harness.system_prompt
                print(f"Remembered in {p}")
            continue
        if line == "/clear":
            harness.reset()
            print("History cleared.")
            continue
        if line == "/tools":
            names = [t.name for t in (harness.tools.list_tools() if harness.tools else [])]
            print("Tools:", ", ".join(names))
            continue
        if line.startswith("/test "):
            current_test_cmd = line[6:].strip()
            print(f"Test gate command set to: {current_test_cmd}")
            continue
        if line == "/model" or line.startswith("/model ") or line == "/models" or line.startswith("/models "):
            arg = line.split(None, 1)[1].strip() if " " in line else ""
            chosen: str | None = None
            if not arg:
                chosen = _pick_model_interactive(active_model)
            elif arg.lower().startswith("search "):
                chosen = _pick_model_interactive(active_model, query=arg[7:].strip())
            elif "/" not in arg:
                chosen = _pick_model_interactive(active_model, query=arg)
            else:
                chosen = arg
            if chosen:
                active_model = chosen
                harness.model = active_model
                cfg = load_user_config()
                cfg["default_model"] = active_model
                save_user_config(cfg)
                print(f"Switched model to {active_model}")
            continue
        if line == "/review":
            ns_wf = load_workflow(resolve_workflow_path("nightshade", cwd))
            _execute_workflow(
                ns_wf,
                task="Audit current git diff",
                model=active_model,
                model_overrides=model_overrides,
                extra_skills=extra_skills,
                input_path=None,
                test_cmd="",
                out_dir=cwd / "runs",
                stream=stream,
                auto_approve=True,
            )
            continue
        if line.startswith("/crew "):
            crew_task = line[6:].strip()
            _execute_workflow(
                workflow,
                task=crew_task,
                model=active_model,
                model_overrides=model_overrides,
                extra_skills=extra_skills,
                input_path=None,
                test_cmd=current_test_cmd,
                out_dir=cwd / "runs",
                stream=stream,
                auto_approve=approve_all,
            )
            continue

        spinner = ThinkingSpinner(acfg.role)
        try:
            reply = harness.send(
                line,
                stream=stream,
                on_delta=(lambda t: (sys.stdout.write(t), sys.stdout.flush())) if stream else None,
                on_tool_call=lambda n, a: sys.stderr.write(f"\n[{acfg.role}:tool] {n}({_format_args(a)})\n"),
                on_tool_result=lambda n, r: sys.stderr.write(
                    f"[{acfg.role}:result:{n}] {(r.splitlines()[0] if r else '(empty)')[:100]}\n"
                ),
                confirm_tool=confirm_tool,
                on_wait_start=spinner.start,
                on_wait_end=spinner.stop,
            )
            if stream:
                if reply and not reply.endswith("\n"):
                    print()
            elif reply:
                print(reply)
        except KeyboardInterrupt:
            spinner.stop()
            print("\n[interrupted]")
        except Exception as exc:
            spinner.stop()
            print(f"\nError: {exc}", file=sys.stderr)


def _execute_workflow(
    workflow: WorkflowConfig,
    *,
    task: str,
    model: str,
    model_overrides: dict[str, str],
    extra_skills: tuple[str, ...] = (),
    input_path: Path | None,
    test_cmd: str,
    out_dir: Path,
    stream: bool,
    auto_approve: bool,
    resume_dir: Path | None = None,
    from_stage: str | None = None,
) -> int:
    spinner_holder: dict[str, ThinkingSpinner] = {}
    approve_all = auto_approve

    def on_stage(title: str) -> None:
        print(f"\n{'─' * 72}\n{title}\n{'─' * 72}", flush=True)

    def on_agent_start(role: str, agent_model: str) -> None:
        print(f"\n[{role} | {agent_model}]\n", flush=True)

    def on_delta(text: str) -> None:
        sys.stdout.write(text)
        sys.stdout.flush()

    def on_agent_end(role: str, reply: str) -> None:
        if stream:
            if reply and not reply.endswith("\n"):
                sys.stdout.write("\n")
                sys.stdout.flush()
        elif reply:
            print(reply, flush=True)

    def on_tool_call(role: str, name: str, args: dict[str, Any]) -> None:
        sys.stderr.write(f"\n[{role}:tool] {name}({_format_args(args)})\n")
        sys.stderr.flush()

    def on_tool_result(role: str, name: str, result: str) -> None:
        first = (result.splitlines()[0] if result else "(empty)")[:100]
        sys.stderr.write(f"[{role}:result:{name}] {first}\n")
        sys.stderr.flush()

    def confirm_tool(role: str, name: str, args: dict[str, Any]) -> bool:
        nonlocal approve_all
        if approve_all:
            return True
        if not sys.stdin.isatty():
            return False
        try:
            ans = input(f"Allow {role} to run {name}? [y/N/a(ll)]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        if ans in {"a", "all"}:
            approve_all = True
            return True
        return ans in {"y", "yes"}

    def confirm_checkpoint(stage_id: str, message: str, files: list[Path]) -> bool:
        print(f"\n[Checkpoint: {stage_id}] {message}", flush=True)
        for fp in files:
            status = "ok" if fp.is_file() else "missing"
            print(f"  - {fp} [{status}]", flush=True)
        if approve_all:
            return True
        if not sys.stdin.isatty():
            return False
        try:
            ans = input(f"Approve checkpoint '{stage_id}' and continue? [y/N]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False
        return ans in {"y", "yes"}

    def on_wait_start(role: str) -> None:
        sp = ThinkingSpinner(role)
        spinner_holder["current"] = sp
        sp.start()

    def on_wait_end(role: str) -> None:
        sp = spinner_holder.pop("current", None)
        if sp is not None:
            sp.stop()

    engine = WorkflowEngine(
        workflow,
        default_model=model,
        model_overrides=model_overrides,
        extra_skills=extra_skills,
        stream=stream,
        auto_approve=auto_approve,
        on_stage=on_stage,
        on_agent_start=on_agent_start,
        on_delta=on_delta,
        on_agent_end=on_agent_end,
        on_tool_call=on_tool_call,
        on_tool_result=on_tool_result,
        confirm_tool=confirm_tool,
        confirm_checkpoint=confirm_checkpoint,
        on_wait_start=on_wait_start,
        on_wait_end=on_wait_end,
    )

    try:
        result = engine.run(
            task=task,
            input_path=input_path,
            cwd=Path.cwd(),
            out_dir=out_dir,
            variables={"test_cmd": test_cmd},
            resume_dir=resume_dir,
            from_stage=from_stage,
        )
    except KeyboardInterrupt:
        on_wait_end("")
        print("\n[interrupted]", file=sys.stderr)
        return 130
    except Exception as exc:
        on_wait_end("")
        print(f"\nError: {exc}", file=sys.stderr)
        return 1

    print(f"\n{'=' * 72}")
    if not result.approved:
        print(f"WARNING: Workflow '{workflow.name}' finished with unapproved gates/reviews.")
        if workflow.workspace == "run_dir" or resume_dir is not None:
            print(f"Resume from last completed stage with:\n  loam --resume {result.workspace}")
    else:
        print(f"Loam '{workflow.name}' complete! Workspace: {result.workspace}")
    if result.skipped_stages:
        print(f"  Resumed (skipped): {', '.join(result.skipped_stages)}")
    if result.usage:
        u = result.usage
        print(
            f"  Audit: {u.get('llm_calls', 0)} LLM call(s) | "
            f"{u.get('total_tokens', 0):,} tokens (in={u.get('prompt_tokens', 0):,}, out={u.get('completion_tokens', 0):,}) | "
            f"est. cost ${u.get('cost_usd', 0.0):.6f}"
        )
    if result.receipt_path is not None:
        print(f"  Receipt: {result.receipt_path} (verify with `loam verify {result.workspace}`)")
    for art, ok in result.artifacts.items():
        print(f"  - {art:24s} [{'ok' if ok else 'missing'}]")
    if result.artifacts.get("index.html"):
        print(f"\nOpen the generated app:\n  open {result.workspace / 'index.html'}")
    return 0 if result.approved else 1


def _build_run_parser(prog: str = "loam") -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=prog,
        description="Loam — config-driven, model-agnostic multi-agent harness.",
    )
    p.add_argument(
        "target",
        nargs="?",
        help="Preset name, YAML path, or command (list | init | setup | logs | verify | eval | replay | memory | skills | run).",
    )
    p.add_argument("rest", nargs="*", help="Task prompt, input file path, or subcommand args.")
    p.add_argument("-i", "--input", type=Path, help="Input file (e.g. CSV for aster/foxglove, doc for sage/reed).")
    p.add_argument("-m", "--model", help="Default LiteLLM model (or set $LOAM_MODEL / $LITELLM_MODEL).")
    p.add_argument(
        "--agent-model",
        action="append",
        default=[],
        help="Per-agent model override in agent_id=model format (repeatable).",
    )
    p.add_argument(
        "--skill",
        action="append",
        default=[],
        help="Skill name or markdown file to inject into this run (repeatable).",
    )
    p.add_argument("--test-cmd", default="", help="Shell command for deterministic test gates (e.g. 'pytest').")
    p.add_argument("--out-dir", type=Path, default=Path("runs"), help="Output folder for run_dir workflows.")
    p.add_argument("--out", type=Path, default=None, help="Output JSON path for `loam eval` report.")
    p.add_argument("--ttl", type=int, default=None, help="TTL in days for `loam memory add`.")
    p.add_argument("--tags", default="", help="Comma-separated tags for `loam memory add`.")
    p.add_argument("--namespace", default=None, help="Memory namespace (.loam/memory/<ns>.md) for `loam memory`.")
    p.add_argument("--global", dest="global_scope", action="store_true", help="Operate on global memory (~/.config/loam/memory.md).")
    p.add_argument(
        "--resume",
        type=Path,
        default=None,
        help="Resume an interrupted run_dir folder from its last completed stage.",
    )
    p.add_argument(
        "--from",
        dest="from_stage",
        default=None,
        help="With --resume or replay, start from this specific stage id.",
    )
    p.add_argument(
        "--models",
        default="",
        help="Comma-separated models to race in `loam replay` (e.g. m1,m2,m3).",
    )
    p.add_argument(
        "--agent",
        dest="target_agent",
        default=None,
        help="Optional single agent id to vary during `loam replay`.",
    )
    p.add_argument("--no-stream", action="store_true", help="Disable token streaming.")
    p.add_argument("-y", "--yes", action="store_true", help="Auto-approve write/edit/command tool calls.")
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = _build_run_parser("loam")
    args = parser.parse_args(argv)

    if not args.target and args.resume is not None:
        resume_path = args.resume.expanduser().resolve()
        if not resume_path.is_dir():
            print(f"Error: resume directory not found: {resume_path}", file=sys.stderr)
            return 2
        saved_state = read_run_state(resume_path)
        inferred_wf = str(saved_state.get("workflow") or "").strip()
        if not inferred_wf:
            print(
                f"Error: could not infer workflow from {resume_path}. "
                "Specify the preset or YAML explicitly (e.g. loam aster --resume <run_dir>).",
                file=sys.stderr,
            )
            return 2
        args.target = inferred_wf

    if not args.target or args.target == "list":
        return _cmd_list()

    if args.target == "init":
        out = Path(args.rest[0]) if args.rest else Path(".loam/custom.yaml")
        return _cmd_init(out)

    if args.target == "logs":
        return _cmd_logs(args.rest)

    if args.target == "verify":
        return _cmd_verify(args.rest)

    if args.target == "eval":
        return _cmd_eval(
            args.rest,
            model=args.model,
            agent_models=args.agent_model,
            extra_skills=tuple(args.skill or ()),
            out_path=args.out,
        )

    if args.target == "replay":
        return _cmd_replay(
            args.rest,
            from_stage=args.from_stage,
            models_raw=args.models,
            target_agent=args.target_agent,
            agent_models=args.agent_model,
            extra_skills=tuple(args.skill or ()),
            out_json=args.out,
        )

    if args.target == "memory":
        return _cmd_memory(
            args.rest,
            model=args.model,
            auto_approve=args.yes,
            ttl_days=args.ttl,
            tags_raw=args.tags,
            global_scope=args.global_scope,
            namespace=args.namespace,
        )

    if args.target == "skills":
        return _cmd_skills(args.rest)

    if args.target == "setup":
        return _cmd_setup()

    workflow_arg = args.target
    rest = list(args.rest)
    if workflow_arg == "run":
        if not rest:
            print("Usage: loam run <preset_or_yaml> [task] [--input FILE]", file=sys.stderr)
            return 2
        workflow_arg = rest.pop(0)

    try:
        wf_path = resolve_workflow_path(workflow_arg)
        workflow = load_workflow(wf_path)
        model_overrides = _parse_agent_models(args.agent_model)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    model = resolve_default_model(args.model, workflow.default_model)
    all_agents_have_models = bool(workflow.agents) and all(
        bool(model_overrides.get(aid) or acfg.model)
        for aid, acfg in workflow.agents.items()
    )
    if not model:
        if all_agents_have_models:
            first_aid, first_acfg = next(iter(workflow.agents.items()))
            model = model_overrides.get(first_aid) or first_acfg.model or ""
        else:
            print(
                "Error: no model specified. Pass --model (e.g. --model openrouter/openai/gpt-5-mini) "
                "or set LOAM_MODEL / LITELLM_MODEL.",
                file=sys.stderr,
            )
            return 2

    input_path = args.input
    task_parts: list[str] = []
    for token in rest:
        p = Path(token).expanduser()
        if input_path is None and p.is_file() and workflow.input_mode in {"csv", "file"}:
            input_path = p.resolve()
        else:
            task_parts.append(token)
    task = " ".join(task_parts).strip()

    extra_skills = tuple(args.skill or ())

    if workflow.interactive_agent and not task and input_path is None and args.resume is None:
        return _run_interactive_repl(
            workflow,
            model=model,
            model_overrides=model_overrides,
            extra_skills=extra_skills,
            test_cmd=args.test_cmd,
            stream=not args.no_stream,
            auto_approve=args.yes,
        )

    return _execute_workflow(
        workflow,
        task=task,
        model=model,
        model_overrides=model_overrides,
        extra_skills=extra_skills,
        input_path=input_path,
        test_cmd=args.test_cmd,
        out_dir=args.out_dir,
        stream=not args.no_stream,
        auto_approve=args.yes,
        resume_dir=args.resume,
        from_stage=args.from_stage,
    )


def moss_main(argv: list[str] | None = None) -> int:
    """Direct CLI alias for `loam moss`."""
    raw = list(sys.argv[1:] if argv is None else argv)
    return main(["moss", *raw])


if __name__ == "__main__":
    raise SystemExit(main())
