from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from typing import Any

from loam.config import AgentConfig, StageConfig, WorkflowConfig, load_user_config
from loam.harness import Harness
from loam.mcp import MCPManager
from loam.memory import load_memory
from loam.skills import load_skills_block
from loam.tools import ToolRegistry, create_default_tools, create_spawn_subagent_tool
from loam.validators import (
    capture_git_changes,
    inject_model_json,
    run_validator,
    summarize_csv,
    summarize_model_schema,
)


class _SafeFormat(dict):
    def __missing__(self, key: str) -> str:
        return ""


class TraceLogger:
    """Append-only JSONL event log for every stage, turn, tool call, and gate."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, event: str, **fields: Any) -> None:
        record = {"ts": datetime.now(timezone.utc).isoformat(), "event": event, **fields}
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")


@dataclass
class RunResult:
    workflow_name: str
    workspace: Path
    approved: bool = True
    stage_outputs: dict[str, str] = field(default_factory=dict)
    artifacts: dict[str, bool] = field(default_factory=dict)


class WorkflowEngine:
    """Generic config-driven multi-agent orchestrator powered by YAML workflows."""

    def __init__(
        self,
        workflow: WorkflowConfig,
        *,
        default_model: str,
        model_overrides: dict[str, str] | None = None,
        extra_skills: tuple[str, ...] | list[str] = (),
        stream: bool = True,
        auto_approve: bool = False,
        on_stage: Callable[[str], None] | None = None,
        on_agent_start: Callable[[str, str], None] | None = None,
        on_delta: Callable[[str], None] | None = None,
        on_agent_end: Callable[[str, str], None] | None = None,
        on_tool_call: Callable[[str, str, dict[str, Any]], None] | None = None,
        on_tool_result: Callable[[str, str, str], None] | None = None,
        confirm_tool: Callable[[str, str, dict[str, Any]], bool] | None = None,
        on_wait_start: Callable[[str], None] | None = None,
        on_wait_end: Callable[[str], None] | None = None,
    ) -> None:
        self.workflow = workflow
        self.default_model = default_model
        self.model_overrides = model_overrides or {}
        self.extra_skills = tuple(extra_skills)
        self.stream = stream
        self.auto_approve = auto_approve
        self.on_stage = on_stage
        self.on_agent_start = on_agent_start
        self.on_delta = on_delta
        self.on_agent_end = on_agent_end
        self.on_tool_call = on_tool_call
        self.on_tool_result = on_tool_result
        self.confirm_tool = confirm_tool
        self.on_wait_start = on_wait_start
        self.on_wait_end = on_wait_end

    def _model_for(self, agent_cfg: AgentConfig) -> str:
        return self.model_overrides.get(agent_cfg.id) or agent_cfg.model or self.default_model

    def _compose_system_prompt(
        self,
        agent_cfg: AgentConfig,
        memory_block: str,
        base_cwd: Path,
    ) -> str:
        parts = [agent_cfg.prompt]
        user_cfg = load_user_config()
        default_skills = tuple(user_cfg.get("skills") or ())
        combined_skills = list(
            dict.fromkeys([*default_skills, *self.workflow.skills, *self.extra_skills, *agent_cfg.skills])
        )
        skills_block = load_skills_block(combined_skills, cwd=base_cwd)
        if skills_block:
            parts.append(skills_block)
        if memory_block:
            parts.append(memory_block)
        return "\n\n".join(p for p in parts if p)

    def _build_agent(
        self,
        agent_cfg: AgentConfig,
        workspace: Path,
        *,
        base_cwd: Path,
        memory_block: str = "",
        mcp_manager: MCPManager | None = None,
    ) -> Harness:
        model = self._model_for(agent_cfg)
        base_tools = create_default_tools(workspace, strict_workspace=self.workflow.strict_workspace)
        registry = base_tools.subset(agent_cfg.tools)
        if "spawn_subagent" in agent_cfg.tools:
            registry.register(
                create_spawn_subagent_tool(
                    workspace,
                    model=model,
                    strict_workspace=self.workflow.strict_workspace,
                )
            )
        if mcp_manager is not None:
            allowed_mcp = set(agent_cfg.mcp_servers)
            for tool in mcp_manager._tools:
                if not allowed_mcp or any(tool.name.startswith(f"mcp_{srv}_") for srv in allowed_mcp):
                    registry.register(tool)
        return Harness(
            model=model,
            system_prompt=self._compose_system_prompt(agent_cfg, memory_block, base_cwd),
            tools=registry,
            max_steps=agent_cfg.max_steps,
        )

    def _send(self, agent_cfg: AgentConfig, harness: Harness, prompt: str, trace: TraceLogger) -> str:
        if self.on_agent_start is not None:
            self.on_agent_start(agent_cfg.role, harness.model)
        trace.log("agent_start", agent=agent_cfg.id, role=agent_cfg.role, model=harness.model)

        def _tc(name: str, args: dict[str, Any]) -> None:
            trace.log("tool_call", agent=agent_cfg.id, tool=name, args=args)
            if self.on_tool_call is not None:
                self.on_tool_call(agent_cfg.role, name, args)

        def _tr(name: str, res: str) -> None:
            trace.log("tool_result", agent=agent_cfg.id, tool=name, preview=res[:200])
            if self.on_tool_result is not None:
                self.on_tool_result(agent_cfg.role, name, res)

        confirm = None if self.auto_approve else (
            (lambda n, a: self.confirm_tool(agent_cfg.role, n, a)) if self.confirm_tool else None
        )

        reply = harness.send(
            prompt,
            stream=self.stream,
            on_delta=self.on_delta if self.stream else None,
            on_tool_call=_tc,
            on_tool_result=_tr,
            confirm_tool=confirm,
            on_wait_start=(lambda: self.on_wait_start(agent_cfg.role)) if self.on_wait_start else None,
            on_wait_end=(lambda: self.on_wait_end(agent_cfg.role)) if self.on_wait_end else None,
        )
        if self.on_agent_end is not None:
            self.on_agent_end(agent_cfg.role, reply)
        trace.log("agent_end", agent=agent_cfg.id, chars=len(reply))
        return reply

    def _prepare_workspace(
        self,
        *,
        cwd: Path,
        out_dir: Path,
        input_path: Path | None,
    ) -> tuple[Path, dict[str, str]]:
        extra_vars: dict[str, str] = {}
        if self.workflow.workspace == "run_dir":
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            stem = input_path.stem if input_path else self.workflow.name
            safe_stem = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in stem)
            workspace = (out_dir / f"{ts}_{self.workflow.name}_{safe_stem}").resolve()
            workspace.mkdir(parents=True, exist_ok=True)
            if input_path is not None and input_path.is_file():
                if self.workflow.input_mode == "csv" or input_path.suffix.lower() == ".csv":
                    dest = workspace / "data.csv"
                    shutil.copy2(input_path, dest)
                    preview = summarize_csv(dest)
                    (workspace / "data_preview.md").write_text(preview, encoding="utf-8")
                    extra_vars["data_preview"] = preview
                    extra_vars["input_file"] = "data.csv"
                else:
                    dest = workspace / input_path.name
                    shutil.copy2(input_path, dest)
                    extra_vars["input_file"] = input_path.name
        else:
            workspace = cwd.resolve()
            if input_path is not None:
                extra_vars["input_file"] = str(input_path)
        return workspace, extra_vars

    def run(
        self,
        *,
        task: str = "",
        input_path: Path | None = None,
        cwd: Path | None = None,
        out_dir: Path | None = None,
        variables: dict[str, str] | None = None,
    ) -> RunResult:
        base_cwd = (cwd or Path.cwd()).resolve()
        base_out = (out_dir or base_cwd / "runs").resolve()
        workspace, prep_vars = self._prepare_workspace(
            cwd=base_cwd, out_dir=base_out, input_path=input_path
        )

        trace_path = (
            workspace / "trace.jsonl"
            if self.workflow.workspace == "run_dir"
            else workspace / ".loam" / "trace.jsonl"
        )
        trace = TraceLogger(trace_path)
        trace.log("run_start", workflow=self.workflow.name, workspace=str(workspace), task=task)

        ctx: dict[str, str] = {
            "task": task or "(no explicit task provided)",
            "goal": task,
            "workspace": str(workspace),
            "test_cmd": "",
            "git_diff": capture_git_changes(workspace) if self.workflow.workspace == "cwd" else "",
            **prep_vars,
            **(variables or {}),
        }

        memory_block = (
            load_memory(base_cwd, extra_files=self.workflow.memory_files)
            if self.workflow.memory_enabled
            else ""
        )

        mcp_manager: MCPManager | None = None
        if self.workflow.mcp_servers:
            mcp_manager = MCPManager(self.workflow.mcp_servers, cwd=workspace)
            mcp_tools = mcp_manager.start_all()
            trace.log("mcp_started", servers=[s.name for s in self.workflow.mcp_servers], tools=len(mcp_tools))

        try:
            agents_map = {
                aid: self._build_agent(
                    acfg,
                    workspace,
                    base_cwd=base_cwd,
                    memory_block=memory_block,
                    mcp_manager=mcp_manager,
                )
                for aid, acfg in self.workflow.agents.items()
            }
            result = RunResult(workflow_name=self.workflow.name, workspace=workspace, approved=True)

            stage_by_id = {st.id: st for st in self.workflow.stages}

            for stage in self.workflow.stages:
                if self.on_stage is not None:
                    self.on_stage(f"Stage: {stage.id} ({stage.type})")
                trace.log("stage_start", stage=stage.id, type=stage.type)

                if stage.type == "single":
                    out = self._run_single(stage, agents_map, workspace, ctx, trace)
                    result.stage_outputs[stage.id] = out
                    ctx[f"stage_{stage.id}"] = out

                elif stage.type == "debate":
                    out = self._run_debate(stage, agents_map, workspace, ctx, trace)
                    result.stage_outputs[stage.id] = out
                    ctx[f"stage_{stage.id}"] = out

                elif stage.type == "gate":
                    passed, report = self._run_gate(stage, stage_by_id, agents_map, workspace, ctx, trace)
                    result.stage_outputs[stage.id] = report
                    ctx[f"stage_{stage.id}"] = report
                    if not passed:
                        result.approved = False

                elif stage.type == "parallel_review":
                    approved, report = self._run_parallel_review(
                        stage,
                        agents_map,
                        workspace,
                        ctx,
                        trace,
                        base_cwd=base_cwd,
                        memory_block=memory_block,
                        mcp_manager=mcp_manager,
                    )
                    result.stage_outputs[stage.id] = report
                    ctx[f"stage_{stage.id}"] = report
                    if not approved:
                        result.approved = False

                # Refresh dynamic workspace snapshots between stages
                if self.workflow.workspace == "cwd":
                    ctx["git_diff"] = capture_git_changes(workspace)
                if (workspace / "model.json").exists():
                    ctx["model_schema"] = summarize_model_schema(workspace / "model.json")

            for art in self.workflow.artifacts:
                result.artifacts[art] = (workspace / art).exists()
            trace.log("run_end", approved=result.approved, artifacts=result.artifacts)
            return result
        finally:
            if mcp_manager is not None:
                mcp_manager.close_all()

    def _run_single(
        self,
        stage: StageConfig,
        agents_map: dict[str, Harness],
        workspace: Path,
        ctx: dict[str, str],
        trace: TraceLogger,
    ) -> str:
        aid = str(stage.raw["agent"])
        acfg = self.workflow.agents[aid]
        harness = agents_map[aid]
        prompt = str(stage.raw.get("prompt") or "{task}").format_map(_SafeFormat(ctx))
        reply = self._send(acfg, harness, prompt, trace)

        req_files = stage.raw.get("required_files") or []
        if req_files:
            missing = [f for f in req_files if not (workspace / f).exists() or (workspace / f).stat().st_size == 0]
            if missing:
                nudge = (
                    f"Required output file(s) are still missing or empty: {', '.join(missing)}. "
                    "Write them now using your tools before finishing."
                )
                reply = self._send(acfg, harness, nudge, trace)

        if stage.raw.get("post_hook") == "inject_model_json":
            inject_model_json(workspace / "index.html", workspace / "model.json")
        return reply

    def _run_debate(
        self,
        stage: StageConfig,
        agents_map: dict[str, Harness],
        workspace: Path,
        ctx: dict[str, str],
        trace: TraceLogger,
    ) -> str:
        id_a = str(stage.raw["agent_a"])
        id_b = str(stage.raw["agent_b"])
        cfg_a, cfg_b = self.workflow.agents[id_a], self.workflow.agents[id_b]
        ha, hb = agents_map[id_a], agents_map[id_b]
        max_rounds = int(stage.raw.get("max_rounds", 3))
        stop_marker = str(stage.raw.get("stop_marker", "SPEC_LOCKED"))
        transcript_lines: list[str] = [f"# Debate Transcript ({cfg_a.role} <-> {cfg_b.role})\n"]

        kickoff = str(stage.raw.get("prompt") or "Start the discovery discussion for: {task}").format_map(
            _SafeFormat(ctx)
        )
        locked = False
        last_a = ""
        for rnd in range(1, max_rounds + 1):
            msg_a = kickoff if rnd == 1 else f"{cfg_b.role} replied:\n\n{last_b}\n\nRespond, and if ready to lock the plan, write the spec file and end with {stop_marker}."
            last_a = self._send(cfg_a, ha, msg_a, trace)
            transcript_lines.append(f"## Round {rnd} — {cfg_a.role}\n\n{last_a}\n")
            if stop_marker in last_a:
                locked = True
                break

            msg_b = f"{cfg_a.role} pitched:\n\n{last_a}\n\nInspect the workspace/data and give concise, evidence-backed feedback."
            last_b = self._send(cfg_b, hb, msg_b, trace)
            transcript_lines.append(f"## Round {rnd} — {cfg_b.role}\n\n{last_b}\n")

        if not locked:
            wrap = f"Time's up on the discussion. Finalize the agreed spec file now and end your message with {stop_marker}."
            last_a = self._send(cfg_a, ha, wrap, trace)
            transcript_lines.append(f"## Wrap-Up — {cfg_a.role}\n\n{last_a}\n")

        transcript_file = stage.raw.get("transcript_file", "meeting_transcript.md")
        if transcript_file:
            (workspace / str(transcript_file)).write_text("\n".join(transcript_lines), encoding="utf-8")
        return last_a

    def _run_gate(
        self,
        stage: StageConfig,
        stage_by_id: dict[str, StageConfig],
        agents_map: dict[str, Harness],
        workspace: Path,
        ctx: dict[str, str],
        trace: TraceLogger,
    ) -> tuple[bool, str]:
        validator = str(stage.raw.get("validator") or "shell")
        on_fail = stage.raw.get("on_fail") or {}
        loop_to = on_fail.get("loop_to")
        max_retries = int(on_fail.get("max_retries", 0))

        for attempt in range(max_retries + 1):
            passed, report = run_validator(validator, workspace, stage.raw, ctx)
            trace.log("gate", stage=stage.id, validator=validator, passed=passed, attempt=attempt + 1)
            if passed or not loop_to or attempt >= max_retries:
                return passed, report

            target_stage = stage_by_id.get(str(loop_to))
            if target_stage is None or "agent" not in target_stage.raw:
                return False, report
            fix_id = str(target_stage.raw["agent"])
            fix_cfg = self.workflow.agents[fix_id]
            fix_prompt = (
                f"Gate '{stage.id}' FAILED:\n\n{report}\n\n"
                "Diagnose the failure, fix the root cause in the workspace, and summarize what you changed."
            )
            self._send(fix_cfg, agents_map[fix_id], fix_prompt, trace)
            if target_stage.raw.get("post_hook") == "inject_model_json":
                inject_model_json(workspace / "index.html", workspace / "model.json")
        return False, "Gate failed."

    def _run_parallel_review(
        self,
        stage: StageConfig,
        agents_map: dict[str, Harness],
        workspace: Path,
        ctx: dict[str, str],
        trace: TraceLogger,
        *,
        base_cwd: Path,
        memory_block: str = "",
        mcp_manager: MCPManager | None = None,
    ) -> tuple[bool, str]:
        reviewer_ids = [str(r) for r in (stage.raw.get("agents") or [])]
        fixer_id = stage.raw.get("fixer_agent")
        approve_marker = str(stage.raw.get("approve_marker", "APPROVED"))
        max_rounds = int(stage.raw.get("max_rounds", 3))
        validator_name = stage.raw.get("validator")
        notes_file = stage.raw.get("notes_file")
        review_prompt_tmpl = str(
            stage.raw.get("prompt")
            or "Audit the current workspace changes/artifacts.\n\n{git_diff}\n\n{validator_report}\n\n"
               "If everything is clean and bug-free, end with APPROVED. Otherwise list exact fixes."
        )

        notes: list[str] = ["# Review Log\n"]
        all_approved = False

        for rnd in range(1, max_rounds + 1):
            val_ok = True
            val_report = ""
            if validator_name:
                val_ok, val_report = run_validator(str(validator_name), workspace, stage.raw, ctx)
                trace.log("review_validator", stage=stage.id, round=rnd, passed=val_ok)
            ctx["validator_report"] = f"Automated Check ({'PASS' if val_ok else 'FAIL'}):\n{val_report}" if val_report else ""
            if self.workflow.workspace == "cwd":
                ctx["git_diff"] = capture_git_changes(workspace)
            if (workspace / "model.json").exists():
                ctx["model_schema"] = summarize_model_schema(workspace / "model.json")

            round_feedback: list[str] = []
            round_approved = val_ok
            notes.append(f"## Round {rnd}\n")
            if val_report:
                notes.append(f"**Automated Check:** {'PASS' if val_ok else 'FAIL'}\n```\n{val_report}\n```\n")

            for rid in reviewer_ids:
                rcfg = self.workflow.agents[rid]
                # Fresh read-only reviewer harness per round so it sees updated files cleanly
                r_harness = self._build_agent(
                    rcfg,
                    workspace,
                    base_cwd=base_cwd,
                    memory_block=memory_block,
                    mcp_manager=mcp_manager,
                )
                reply = self._send(rcfg, r_harness, review_prompt_tmpl.format_map(_SafeFormat(ctx)), trace)
                notes.append(f"### {rcfg.role}\n\n{reply}\n")
                if approve_marker not in reply.splitlines()[-3:]:
                    round_approved = False
                    round_feedback.append(f"[{rcfg.role}]\n{reply}")

            if round_approved:
                all_approved = True
                break

            if not fixer_id or rnd >= max_rounds:
                break

            fix_cfg = self.workflow.agents[str(fixer_id)]
            fix_msg = (
                f"Review Round {rnd} requested fixes:\n\n"
                + (f"{ctx['validator_report']}\n\n" if not val_ok else "")
                + "\n\n".join(round_feedback)
                + "\n\nApply all fixes cleanly now."
            )
            self._send(fix_cfg, agents_map[str(fixer_id)], fix_msg, trace)
            if stage.raw.get("post_hook") == "inject_model_json":
                inject_model_json(workspace / "index.html", workspace / "model.json")

        joined_notes = "\n".join(notes)
        if notes_file:
            (workspace / str(notes_file)).write_text(joined_notes, encoding="utf-8")
        return all_approved, joined_notes
