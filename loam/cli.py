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
from loam.engine import WorkflowEngine
from loam.harness import Harness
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


def _run_interactive_repl(
    workflow: WorkflowConfig,
    *,
    model: str,
    model_overrides: dict[str, str],
    test_cmd: str,
    stream: bool,
    auto_approve: bool,
) -> int:
    cwd = Path.cwd().resolve()
    agent_id = workflow.interactive_agent or next(iter(workflow.agents))
    acfg = workflow.agents[agent_id]
    active_model = model_overrides.get(agent_id) or acfg.model or model

    def _build_repl_harness(m: str) -> Harness:
        tools = create_default_tools(cwd, strict_workspace=workflow.strict_workspace).subset(acfg.tools)
        if "spawn_subagent" in acfg.tools:
            tools.register(create_spawn_subagent_tool(cwd, model=m, strict_workspace=workflow.strict_workspace))
        return Harness(model=m, system_prompt=acfg.prompt, tools=tools, max_steps=acfg.max_steps)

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
        if line in {"/exit", "/quit"}:
            return 0
        if line == "/help":
            print(
                "Commands:\n"
                "  /crew <task>    Run full multi-stage workflow (code -> tests -> review/security)\n"
                "  /review         Run Nightshade read-only security + code audit on current git diff\n"
                "  /test <cmd>     Set deterministic test command for /crew\n"
                "  /model <name>   Switch active model (and save as default)\n"
                "  /tools          List active tools\n"
                "  /clear          Reset conversation history\n"
                "  /exit           Quit"
            )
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
        if line.startswith("/model "):
            active_model = line[7:].strip()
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
    input_path: Path | None,
    test_cmd: str,
    out_dir: Path,
    stream: bool,
    auto_approve: bool,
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
        stream=stream,
        auto_approve=auto_approve,
        on_stage=on_stage,
        on_agent_start=on_agent_start,
        on_delta=on_delta,
        on_agent_end=on_agent_end,
        on_tool_call=on_tool_call,
        on_tool_result=on_tool_result,
        confirm_tool=confirm_tool,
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
    else:
        print(f"Loam '{workflow.name}' complete! Workspace: {result.workspace}")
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
    p.add_argument("target", nargs="?", help="Preset name, YAML workflow path, or subcommand (list | init | run).")
    p.add_argument("rest", nargs="*", help="Task prompt or input file path.")
    p.add_argument("-i", "--input", type=Path, help="Input file (e.g. CSV for aster/foxglove, doc for sage/reed).")
    p.add_argument("-m", "--model", help="Default LiteLLM model (or set $LOAM_MODEL / $LITELLM_MODEL).")
    p.add_argument(
        "--agent-model",
        action="append",
        default=[],
        help="Per-agent model override in agent_id=model format (repeatable).",
    )
    p.add_argument("--test-cmd", default="", help="Shell command for deterministic test gates (e.g. 'pytest').")
    p.add_argument("--out-dir", type=Path, default=Path("runs"), help="Output folder for run_dir workflows.")
    p.add_argument("--no-stream", action="store_true", help="Disable token streaming.")
    p.add_argument("-y", "--yes", action="store_true", help="Auto-approve write/edit/command tool calls.")
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = _build_run_parser("loam")
    args = parser.parse_args(argv)

    if not args.target or args.target == "list":
        return _cmd_list()

    if args.target == "init":
        out = Path(args.rest[0]) if args.rest else Path(".loam/custom.yaml")
        return _cmd_init(out)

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
    if not model:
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

    if workflow.interactive_agent and not task and input_path is None:
        return _run_interactive_repl(
            workflow,
            model=model,
            model_overrides=model_overrides,
            test_cmd=args.test_cmd,
            stream=not args.no_stream,
            auto_approve=args.yes,
        )

    return _execute_workflow(
        workflow,
        task=task,
        model=model,
        model_overrides=model_overrides,
        input_path=input_path,
        test_cmd=args.test_cmd,
        out_dir=args.out_dir,
        stream=not args.no_stream,
        auto_approve=args.yes,
    )


def moss_main(argv: list[str] | None = None) -> int:
    """Direct CLI alias for `loam moss`."""
    raw = list(sys.argv[1:] if argv is None else argv)
    return main(["moss", *raw])


if __name__ == "__main__":
    raise SystemExit(main())
