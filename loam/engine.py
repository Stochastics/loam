from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import time
from typing import Any

from loam.config import AgentConfig, StageConfig, WorkflowConfig, load_user_config
from loam.harness import Harness
from loam.mcp import MCPManager
from loam.memory import load_memory
from loam.skills import load_skills_block
from loam.tools import ToolRegistry, create_default_tools, create_spawn_subagent_tool, load_plugin_tools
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
    skipped_stages: list[str] = field(default_factory=list)
    receipt_path: Path | None = None
    usage: dict[str, Any] = field(default_factory=dict)


STATE_FILENAME = "state.json"
RECEIPT_FILENAME = "receipt.json"
MAX_TRACE_TOOL_OUTPUT_CHARS = 4_000


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _canonical_receipt_hash(receipt_body: dict[str, Any]) -> str:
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
    expected_self = _canonical_receipt_hash(data)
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
                # Also check relative to receipt directory (e.g. .loam/trace.jsonl)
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


def read_run_state(run_dir: Path) -> dict[str, Any]:
    """Read saved run state from state.json (or fall back to trace.jsonl metadata)."""
    state_path = run_dir / STATE_FILENAME
    if state_path.is_file():
        try:
            raw = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except (OSError, json.JSONDecodeError):
            pass

    # Fallback for older run folders created before state.json existed
    state: dict[str, Any] = {
        "workflow": "",
        "task": "",
        "completed_stages": [],
        "stage_outputs": {},
        "ctx": {},
    }
    trace_path = run_dir / "trace.jsonl"
    if trace_path.is_file():
        completed: list[str] = []
        for line in trace_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            etype = ev.get("event")
            if etype == "run_start":
                state["workflow"] = str(ev.get("workflow") or "")
                state["task"] = str(ev.get("task") or "")
            elif etype == "stage_end" and ev.get("approved", True):
                sid = str(ev.get("stage") or "")
                if sid and sid not in completed:
                    completed.append(sid)
        state["completed_stages"] = completed
    return state


def _write_run_state(state_path: Path, state: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(state_path)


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
        confirm_checkpoint: Callable[[str, str, list[Path]], bool] | None = None,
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
        self.confirm_checkpoint = confirm_checkpoint
        self.on_wait_start = on_wait_start
        self.on_wait_end = on_wait_end
        self._run_usage: dict[str, Any] = {}

    def _reset_run_usage(self) -> None:
        self._run_usage = {
            "llm_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "llm_latency_ms": 0.0,
            "by_agent": {},
        }

    def _record_llm_usage(self, agent_id: str, meta: dict[str, Any]) -> None:
        if not self._run_usage:
            self._reset_run_usage()
        u = self._run_usage
        u["llm_calls"] += 1
        u["prompt_tokens"] += int(meta.get("prompt_tokens") or 0)
        u["completion_tokens"] += int(meta.get("completion_tokens") or 0)
        u["total_tokens"] += int(meta.get("total_tokens") or 0)
        u["cost_usd"] = round(u["cost_usd"] + float(meta.get("cost_usd") or 0.0), 8)
        u["llm_latency_ms"] = round(u["llm_latency_ms"] + float(meta.get("latency_ms") or 0.0), 1)
        by_agent = u["by_agent"].setdefault(
            agent_id,
            {
                "model": str(meta.get("model") or ""),
                "llm_calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "cost_usd": 0.0,
                "latency_ms": 0.0,
            },
        )
        if meta.get("model"):
            by_agent["model"] = str(meta["model"])
        by_agent["llm_calls"] += 1
        by_agent["prompt_tokens"] += int(meta.get("prompt_tokens") or 0)
        by_agent["completion_tokens"] += int(meta.get("completion_tokens") or 0)
        by_agent["total_tokens"] += int(meta.get("total_tokens") or 0)
        by_agent["cost_usd"] = round(by_agent["cost_usd"] + float(meta.get("cost_usd") or 0.0), 8)
        by_agent["latency_ms"] = round(by_agent["latency_ms"] + float(meta.get("latency_ms") or 0.0), 1)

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
        plugin_tools = load_plugin_tools(base_cwd, workspace=workspace)
        for ptool in plugin_tools:
            if ptool.name in agent_cfg.tools:
                registry.register(ptool)
        return Harness(
            model=model,
            system_prompt=self._compose_system_prompt(agent_cfg, memory_block, base_cwd),
            tools=registry,
            max_steps=agent_cfg.max_steps,
        )

    def _send(self, agent_cfg: AgentConfig, harness: Harness, prompt: str, trace: TraceLogger) -> str:
        if self.on_agent_start is not None:
            self.on_agent_start(agent_cfg.role, harness.model)
        turn_t0 = time.monotonic()
        trace.log(
            "agent_start",
            agent=agent_cfg.id,
            role=agent_cfg.role,
            model=harness.model,
            prompt_sha256=sha256_text(prompt),
            prompt=prompt,
        )

        def _tc(name: str, args: dict[str, Any]) -> None:
            trace.log("tool_call", agent=agent_cfg.id, tool=name, args=args)
            if self.on_tool_call is not None:
                self.on_tool_call(agent_cfg.role, name, args)

        def _tr(name: str, res: str) -> None:
            trace.log(
                "tool_result",
                agent=agent_cfg.id,
                tool=name,
                chars=len(res),
                output_sha256=sha256_text(res),
                preview=res[:200],
                output=res[:MAX_TRACE_TOOL_OUTPUT_CHARS],
            )
            if self.on_tool_result is not None:
                self.on_tool_result(agent_cfg.role, name, res)

        def _on_llm(meta: dict[str, Any]) -> None:
            self._record_llm_usage(agent_cfg.id, meta)
            trace.log(
                "llm_call",
                agent=agent_cfg.id,
                model=meta.get("model", harness.model),
                latency_ms=meta.get("latency_ms", 0.0),
                prompt_tokens=meta.get("prompt_tokens", 0),
                completion_tokens=meta.get("completion_tokens", 0),
                total_tokens=meta.get("total_tokens", 0),
                cost_usd=meta.get("cost_usd", 0.0),
                response_chars=meta.get("response_chars", 0),
                tool_calls=meta.get("tool_calls", []),
            )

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
            on_llm_call=_on_llm,
        )
        turn_ms = round((time.monotonic() - turn_t0) * 1000.0, 1)
        if self.on_agent_end is not None:
            self.on_agent_end(agent_cfg.role, reply)
        trace.log(
            "agent_end",
            agent=agent_cfg.id,
            model=harness.model,
            chars=len(reply),
            latency_ms=turn_ms,
            reply_sha256=sha256_text(reply),
            reply=reply,
        )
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
        resume_dir: Path | None = None,
        from_stage: str | None = None,
    ) -> RunResult:
        base_cwd = (cwd or Path.cwd()).resolve()
        base_out = (out_dir or base_cwd / "runs").resolve()

        valid_stage_ids = [st.id for st in self.workflow.stages]
        if from_stage is not None and from_stage not in valid_stage_ids:
            raise ValueError(
                f"Unknown stage '{from_stage}' for workflow '{self.workflow.name}'. "
                f"Valid stages: {', '.join(valid_stage_ids)}"
            )

        resumed_state: dict[str, Any] = {}
        completed_stages: list[str] = []
        saved_outputs: dict[str, str] = {}
        prep_vars: dict[str, str] = {}

        if resume_dir is not None:
            workspace = resume_dir.expanduser().resolve()
            if not workspace.is_dir():
                raise FileNotFoundError(f"Resume directory not found: {workspace}")
            resumed_state = read_run_state(workspace)
            saved_wf = str(resumed_state.get("workflow") or "")
            if saved_wf and saved_wf != self.workflow.name:
                raise ValueError(
                    f"Cannot resume '{workspace.name}' (workflow '{saved_wf}') "
                    f"with workflow '{self.workflow.name}'."
                )
            if not task:
                task = str(resumed_state.get("task") or "")
            saved_ctx = resumed_state.get("ctx")
            if isinstance(saved_ctx, dict):
                prep_vars.update({str(k): str(v) for k, v in saved_ctx.items()})
            if "data_preview" not in prep_vars and (workspace / "data_preview.md").is_file():
                prep_vars["data_preview"] = (workspace / "data_preview.md").read_text(encoding="utf-8")
            if "input_file" not in prep_vars and (workspace / "data.csv").is_file():
                prep_vars["input_file"] = "data.csv"
            raw_completed = resumed_state.get("completed_stages")
            if isinstance(raw_completed, list):
                completed_stages = [str(s) for s in raw_completed if str(s) in valid_stage_ids]
            raw_outputs = resumed_state.get("stage_outputs")
            if isinstance(raw_outputs, dict):
                saved_outputs = {str(k): str(v) for k, v in raw_outputs.items()}
            if from_stage is not None:
                cut_idx = valid_stage_ids.index(from_stage)
                allowed_prefix = set(valid_stage_ids[:cut_idx])
                completed_stages = [s for s in completed_stages if s in allowed_prefix]
        else:
            workspace, prep_vars = self._prepare_workspace(
                cwd=base_cwd, out_dir=base_out, input_path=input_path
            )

        run_t0 = time.monotonic()
        started_at = datetime.now(timezone.utc).isoformat()
        self._reset_run_usage()
        stage_records: list[dict[str, Any]] = []

        trace_path = (
            workspace / "trace.jsonl"
            if self.workflow.workspace == "run_dir" or resume_dir is not None
            else workspace / ".loam" / "trace.jsonl"
        )
        state_path = (
            workspace / STATE_FILENAME
            if self.workflow.workspace == "run_dir" or resume_dir is not None
            else workspace / ".loam" / STATE_FILENAME
        )
        receipt_path = (
            workspace / RECEIPT_FILENAME
            if self.workflow.workspace == "run_dir" or resume_dir is not None
            else workspace / ".loam" / RECEIPT_FILENAME
        )
        trace = TraceLogger(trace_path)
        if resume_dir is not None:
            trace.log(
                "run_resume",
                workflow=self.workflow.name,
                workspace=str(workspace),
                task=task,
                skipped_stages=completed_stages,
                from_stage=from_stage,
            )
        else:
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
        for sid, out in saved_outputs.items():
            if sid in completed_stages:
                ctx[f"stage_{sid}"] = out
        if (workspace / "model.json").exists():
            ctx["model_schema"] = summarize_model_schema(workspace / "model.json")

        persisted_state: dict[str, Any] = {
            "workflow": self.workflow.name,
            "task": task,
            "completed_stages": list(completed_stages),
            "stage_outputs": {k: v for k, v in saved_outputs.items() if k in completed_stages},
            "ctx": {
                k: v
                for k, v in prep_vars.items()
                if k in {"input_file", "data_preview", "test_cmd"}
            },
        }
        if ctx.get("test_cmd"):
            persisted_state["ctx"]["test_cmd"] = ctx["test_cmd"]
        _write_run_state(state_path, persisted_state)

        memory_block = (
            load_memory(base_cwd, extra_files=self.workflow.memory_files, query=task)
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
                if stage.id in completed_stages:
                    if self.on_stage is not None:
                        self.on_stage(f"Stage: {stage.id} ({stage.type}) [skipped — resumed]")
                    trace.log("stage_skipped", stage=stage.id, type=stage.type, reason="resumed")
                    prev_out = saved_outputs.get(stage.id, "")
                    result.stage_outputs[stage.id] = prev_out
                    result.skipped_stages.append(stage.id)
                    stage_records.append(
                        {"id": stage.id, "type": stage.type, "status": "skipped", "duration_ms": 0.0}
                    )
                    ctx[f"stage_{stage.id}"] = prev_out
                    if (workspace / "model.json").exists():
                        ctx["model_schema"] = summarize_model_schema(workspace / "model.json")
                    continue

                if self.on_stage is not None:
                    self.on_stage(f"Stage: {stage.id} ({stage.type})")
                stage_t0 = time.monotonic()
                trace.log("stage_start", stage=stage.id, type=stage.type)

                stage_ok = True
                stage_out = ""
                if stage.type == "single":
                    stage_out = self._run_single(stage, agents_map, workspace, ctx, trace)
                    result.stage_outputs[stage.id] = stage_out
                    ctx[f"stage_{stage.id}"] = stage_out

                elif stage.type == "debate":
                    stage_out = self._run_debate(stage, agents_map, workspace, ctx, trace)
                    result.stage_outputs[stage.id] = stage_out
                    ctx[f"stage_{stage.id}"] = stage_out

                elif stage.type == "gate":
                    passed, report = self._run_gate(stage, stage_by_id, agents_map, workspace, ctx, trace)
                    stage_out = report
                    result.stage_outputs[stage.id] = report
                    ctx[f"stage_{stage.id}"] = report
                    if not passed:
                        result.approved = False
                        stage_ok = False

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
                    stage_out = report
                    result.stage_outputs[stage.id] = report
                    ctx[f"stage_{stage.id}"] = report
                    if not approved:
                        result.approved = False
                        stage_ok = False

                elif stage.type == "checkpoint":
                    message = str(
                        stage.raw.get("message") or "Review intermediate artifacts before continuing."
                    ).format_map(_SafeFormat(ctx))
                    raw_files = stage.raw.get("files") or ()
                    file_paths = [workspace / str(f) for f in raw_files]
                    require_human = bool(stage.raw.get("require_human", False))
                    if self.confirm_checkpoint is not None:
                        cp_ok = bool(self.confirm_checkpoint(stage.id, message, file_paths))
                    elif self.auto_approve and not require_human:
                        cp_ok = True
                    else:
                        cp_ok = False
                    stage_out = f"CHECKPOINT {'APPROVED' if cp_ok else 'PAUSED'}: {message}"
                    result.stage_outputs[stage.id] = stage_out
                    ctx[f"stage_{stage.id}"] = stage_out
                    trace.log(
                        "checkpoint",
                        stage=stage.id,
                        approved=cp_ok,
                        message=message,
                        files=[p.name for p in file_paths],
                    )
                    if not cp_ok:
                        result.approved = False
                        stage_ok = False

                stage_ms = round((time.monotonic() - stage_t0) * 1000.0, 1)
                trace.log(
                    "stage_end",
                    stage=stage.id,
                    type=stage.type,
                    approved=stage_ok,
                    duration_ms=stage_ms,
                )
                stage_records.append(
                    {
                        "id": stage.id,
                        "type": stage.type,
                        "status": "completed" if stage_ok else "failed",
                        "duration_ms": stage_ms,
                    }
                )
                if stage_ok:
                    if stage.id not in persisted_state["completed_stages"]:
                        persisted_state["completed_stages"].append(stage.id)
                    persisted_state["stage_outputs"][stage.id] = stage_out
                    _write_run_state(state_path, persisted_state)
                elif stage.type == "checkpoint":
                    # Halt downstream stages until human approves and resumes
                    break

                # Refresh dynamic workspace snapshots between stages
                if self.workflow.workspace == "cwd":
                    ctx["git_diff"] = capture_git_changes(workspace)
                if (workspace / "model.json").exists():
                    ctx["model_schema"] = summarize_model_schema(workspace / "model.json")

            for art in self.workflow.artifacts:
                result.artifacts[art] = (workspace / art).exists()

            duration_ms = round((time.monotonic() - run_t0) * 1000.0, 1)
            trace.log(
                "run_end",
                approved=result.approved,
                duration_ms=duration_ms,
                usage=self._run_usage,
                artifacts=result.artifacts,
            )

            # Build tamper-evident receipt.json (hashes inputs, outputs, and final trace.jsonl)
            input_hashes: dict[str, str] = {}
            in_file = ctx.get("input_file")
            if in_file:
                p_in = Path(in_file)
                if not p_in.is_absolute():
                    p_in = workspace / p_in
                if p_in.is_file():
                    input_hashes[in_file] = f"sha256:{sha256_file(p_in)}"

            output_hashes: dict[str, str] = {}
            for art in self.workflow.artifacts:
                p_art = workspace / art
                if p_art.is_file() and art != RECEIPT_FILENAME:
                    output_hashes[art] = f"sha256:{sha256_file(p_art)}"
            if trace_path.is_file():
                rel_trace = (
                    trace_path.relative_to(workspace).as_posix()
                    if trace_path.is_relative_to(workspace)
                    else trace_path.name
                )
                output_hashes[rel_trace] = f"sha256:{sha256_file(trace_path)}"

            gate_verdicts: list[dict[str, Any]] = []
            if trace_path.is_file():
                for line in trace_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if ev.get("event") == "gate":
                        gate_verdicts.append(
                            {
                                "stage": ev.get("stage", ""),
                                "passed": bool(ev.get("passed")),
                                "report": str(ev.get("report", "")),
                            }
                        )

            receipt: dict[str, Any] = {
                "schema_version": "1.0",
                "workflow": self.workflow.name,
                "task": task,
                "workspace": str(workspace),
                "started_at": started_at,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "duration_ms": duration_ms,
                "approved": result.approved,
                "models": {aid: self._model_for(acfg) for aid, acfg in self.workflow.agents.items()},
                "usage": self._run_usage,
                "stages": stage_records,
                "gates": gate_verdicts,
                "inputs": input_hashes,
                "outputs": output_hashes,
            }
            receipt["receipt_sha256"] = _canonical_receipt_hash(receipt)
            _write_run_state(receipt_path, receipt)

            result.receipt_path = receipt_path
            result.usage = dict(self._run_usage)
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
