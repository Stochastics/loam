from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import time
from typing import Any

from loam.config import load_workflow, resolve_workflow_path
from loam.engine import WorkflowEngine, read_run_state, verify_receipt


@dataclass
class ReplayContestant:
    model: str
    workspace: Path
    approved: bool
    receipt_verified: bool
    duration_ms: float
    total_tokens: int
    cost_usd: float
    skipped_stages: list[str] = field(default_factory=list)
    error: str = ""


@dataclass
class ReplayReport:
    workflow: str
    source_run_dir: Path
    from_stage: str
    target_agent: str | None
    started_at: str
    completed_at: str
    contestants: list[ReplayContestant] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow": self.workflow,
            "source_run_dir": str(self.source_run_dir),
            "from_stage": self.from_stage,
            "target_agent": self.target_agent,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "contestants": [
                {
                    "model": c.model,
                    "workspace": str(c.workspace),
                    "approved": c.approved,
                    "receipt_verified": c.receipt_verified,
                    "duration_ms": c.duration_ms,
                    "total_tokens": c.total_tokens,
                    "cost_usd": c.cost_usd,
                    "skipped_stages": c.skipped_stages,
                    "error": c.error,
                }
                for c in self.contestants
            ],
        }


def _safe_slug(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in text).strip("_")[:48] or "model"


def run_stage_replay(
    run_dir: Path,
    *,
    from_stage: str,
    models: list[str],
    workflow_ref: str | None = None,
    target_agent: str | None = None,
    base_overrides: dict[str, str] | None = None,
    extra_skills: tuple[str, ...] = (),
    out_dir: Path | None = None,
    out_json: Path | None = None,
    cwd: Path | None = None,
    on_model_start: Callable[[str, int, int], None] | None = None,
    on_model_end: Callable[[ReplayContestant], None] | None = None,
) -> ReplayReport:
    """Freeze stages before `from_stage` and race multiple models on isolated clones of `run_dir`."""
    src_dir = run_dir.expanduser().resolve()
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Source run directory not found: {src_dir}")
    if not models:
        raise ValueError("Provide at least one model to race.")

    saved = read_run_state(src_dir)
    wf_name = workflow_ref or str(saved.get("workflow") or "").strip()
    if not wf_name:
        raise ValueError(f"Could not infer workflow from {src_dir}. Pass a workflow name or YAML path.")

    base_cwd = (cwd or Path.cwd()).resolve()
    wf_path = resolve_workflow_path(wf_name, base_cwd)
    workflow = load_workflow(wf_path)

    valid_stages = [s.id for s in workflow.stages]
    if from_stage not in valid_stages:
        raise ValueError(f"Unknown stage '{from_stage}' for '{workflow.name}'. Valid: {', '.join(valid_stages)}")
    if target_agent and target_agent not in workflow.agents:
        raise ValueError(
            f"Unknown agent '{target_agent}' for '{workflow.name}'. Valid: {', '.join(workflow.agents)}"
        )

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    race_root = (out_dir or (src_dir.parent / f"replay_{ts}_{from_stage}")).expanduser().resolve()
    race_root.mkdir(parents=True, exist_ok=True)

    started_at = datetime.now(timezone.utc).isoformat()
    contestants: list[ReplayContestant] = []

    for idx, candidate_model in enumerate(models, start=1):
        if on_model_start is not None:
            on_model_start(candidate_model, idx, len(models))

        clone_dir = race_root / f"{idx:02d}_{_safe_slug(candidate_model)}"
        if clone_dir.exists():
            shutil.rmtree(clone_dir)
        shutil.copytree(src_dir, clone_dir)

        overrides = dict(base_overrides or {})
        if target_agent:
            overrides[target_agent] = candidate_model
        else:
            # Override every agent so YAML-pinned models also participate in the A/B race
            for aid in workflow.agents:
                overrides[aid] = candidate_model

        t0 = time.monotonic()
        try:
            engine = WorkflowEngine(
                workflow,
                default_model=candidate_model,
                model_overrides=overrides,
                extra_skills=extra_skills,
                stream=False,
                auto_approve=True,
            )
            res = engine.run(
                cwd=base_cwd,
                resume_dir=clone_dir,
                from_stage=from_stage,
            )
            receipt_ok = False
            if res.receipt_path is not None:
                receipt_ok, _ = verify_receipt(res.receipt_path)
            c = ReplayContestant(
                model=candidate_model,
                workspace=clone_dir,
                approved=res.approved,
                receipt_verified=receipt_ok,
                duration_ms=round((time.monotonic() - t0) * 1000.0, 1),
                total_tokens=int((res.usage or {}).get("total_tokens") or 0),
                cost_usd=round(float((res.usage or {}).get("cost_usd") or 0.0), 8),
                skipped_stages=list(res.skipped_stages),
            )
        except Exception as exc:
            c = ReplayContestant(
                model=candidate_model,
                workspace=clone_dir,
                approved=False,
                receipt_verified=False,
                duration_ms=round((time.monotonic() - t0) * 1000.0, 1),
                total_tokens=0,
                cost_usd=0.0,
                error=str(exc),
            )
        contestants.append(c)
        if on_model_end is not None:
            on_model_end(c)

    report = ReplayReport(
        workflow=workflow.name,
        source_run_dir=src_dir,
        from_stage=from_stage,
        target_agent=target_agent,
        started_at=started_at,
        completed_at=datetime.now(timezone.utc).isoformat(),
        contestants=contestants,
    )
    if out_json is not None:
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
    return report


def format_replay_report(report: ReplayReport) -> str:
    scope = f"agent={report.target_agent}" if report.target_agent else "all agents"
    lines = [
        f"Loam Stage Replay Race: {report.workflow} (from stage '{report.from_stage}', {scope})",
        f"Source: {report.source_run_dir}",
        "",
        f"  {'Model':38s} {'Gate':8s} {'Receipt':8s} {'Time':7s} {'Tokens':8s} {'Cost':10s}",
        f"  {'-' * 38} {'-' * 8} {'-' * 8} {'-' * 7} {'-' * 8} {'-' * 10}",
    ]
    for c in report.contestants:
        gate = "PASS" if c.approved else "FAIL"
        rcpt = "OK" if c.receipt_verified else "ERR"
        dur = f"{c.duration_ms / 1000.0:.2f}s"
        lines.append(
            f"  {c.model[:38]:38s} {gate:8s} {rcpt:8s} {dur:7s} {c.total_tokens:8d} ${c.cost_usd:.6f}"
        )
        if c.error:
            lines.append(f"    error: {c.error}")
    return "\n".join(lines)
