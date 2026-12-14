from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
from typing import Any

import yaml

from loam.config import load_workflow, resolve_workflow_path
from loam.engine import RunResult, WorkflowEngine, verify_receipt
from loam.harness import Harness
from loam.memory import append_memory


@dataclass(frozen=True)
class EvalGrader:
    type: str
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class EvalCase:
    id: str
    task: str
    graders: tuple[EvalGrader, ...]
    files: dict[str, str] = field(default_factory=dict)
    memory: tuple[str, ...] = ()
    input_file: str | None = None
    git_init: bool = False
    test_cmd: str = ""


@dataclass(frozen=True)
class EvalSuite:
    name: str
    description: str
    workflow: str
    cases: tuple[EvalCase, ...]
    source_path: Path | None = None


@dataclass
class GraderResult:
    type: str
    passed: bool
    detail: str


@dataclass
class CaseResult:
    case_id: str
    passed: bool
    approved: bool
    duration_ms: float
    total_tokens: int
    cost_usd: float
    graders: list[GraderResult] = field(default_factory=list)
    error: str = ""


@dataclass
class EvalReport:
    suite_name: str
    workflow: str
    model: str
    model_overrides: dict[str, str]
    started_at: str
    completed_at: str
    total_duration_ms: float
    total_tokens: int
    total_cost_usd: float
    cases: list[CaseResult] = field(default_factory=list)

    @property
    def passed_count(self) -> int:
        return sum(1 for c in self.cases if c.passed)

    @property
    def total_count(self) -> int:
        return len(self.cases)

    @property
    def pass_rate(self) -> float:
        return (self.passed_count / self.total_count) if self.total_count else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "suite": self.suite_name,
            "workflow": self.workflow,
            "model": self.model,
            "model_overrides": self.model_overrides,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "passed": self.passed_count,
            "total": self.total_count,
            "pass_rate": round(self.pass_rate, 4),
            "total_duration_ms": round(self.total_duration_ms, 1),
            "total_tokens": self.total_tokens,
            "total_cost_usd": round(self.total_cost_usd, 8),
            "cases": [
                {
                    "id": c.case_id,
                    "passed": c.passed,
                    "approved": c.approved,
                    "duration_ms": c.duration_ms,
                    "total_tokens": c.total_tokens,
                    "cost_usd": c.cost_usd,
                    "error": c.error,
                    "graders": [
                        {"type": g.type, "passed": g.passed, "detail": g.detail}
                        for g in c.graders
                    ],
                }
                for c in self.cases
            ],
        }


def load_eval_suite(path: Path) -> EvalSuite:
    resolved = path.expanduser().resolve()
    data = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Eval YAML must be a mapping: {resolved}")

    name = str(data.get("name") or resolved.stem).strip()
    description = str(data.get("description") or "").strip()
    workflow = str(data.get("workflow") or "").strip()
    if not workflow:
        raise ValueError(f"Eval suite '{name}' must specify 'workflow'.")

    raw_cases = data.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise ValueError(f"Eval suite '{name}' must define at least one case under 'cases:'.")

    cases: list[EvalCase] = []
    for idx, item in enumerate(raw_cases, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Case #{idx} in '{name}' must be a mapping.")
        cid = str(item.get("id") or f"case_{idx}").strip()
        task = str(item.get("task") or "").strip()
        raw_graders = item.get("graders") or []
        if not isinstance(raw_graders, list) or not raw_graders:
            raise ValueError(f"Case '{cid}' in '{name}' must define at least one grader.")
        graders = tuple(
            EvalGrader(type=str(g.get("type") or "").strip(), raw=dict(g))
            for g in raw_graders
            if isinstance(g, dict) and g.get("type")
        )
        raw_files = item.get("files") or {}
        files = {str(k): str(v) for k, v in raw_files.items()} if isinstance(raw_files, dict) else {}
        raw_mem = item.get("memory") or ()
        memory = tuple(str(m) for m in raw_mem) if isinstance(raw_mem, list) else ()
        cases.append(
            EvalCase(
                id=cid,
                task=task,
                graders=graders,
                files=files,
                memory=memory,
                input_file=str(item["input_file"]).strip() if item.get("input_file") else None,
                git_init=bool(item.get("git_init", False)),
                test_cmd=str(item.get("test_cmd") or "").strip(),
            )
        )

    return EvalSuite(
        name=name,
        description=description,
        workflow=workflow,
        cases=tuple(cases),
        source_path=resolved,
    )


def _init_git_repo(cwd: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=cwd, check=False, capture_output=True)
    subprocess.run(["git", "config", "user.email", "eval@loam.local"], cwd=cwd, check=False, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Loam Eval"], cwd=cwd, check=False, capture_output=True)


def _evaluate_grader(
    grader: EvalGrader,
    result: RunResult,
    *,
    judge_model: str,
) -> GraderResult:
    gtype = grader.type
    raw = grader.raw

    if gtype == "approved":
        expected = bool(raw.get("expected", True))
        ok = result.approved is expected
        return GraderResult(
            type=gtype,
            passed=ok,
            detail=f"approved={result.approved} (expected={expected})",
        )

    if gtype in {"output_contains", "output_not_contains"}:
        needle = str(raw.get("text") or "")
        stage_id = raw.get("stage")
        haystack = (
            str(result.stage_outputs.get(str(stage_id), ""))
            if stage_id
            else "\n".join(str(v) for v in result.stage_outputs.values())
        )
        case_sensitive = bool(raw.get("case_sensitive", False))
        found = (needle in haystack) if case_sensitive else (needle.lower() in haystack.lower())
        ok = found if gtype == "output_contains" else (not found)
        return GraderResult(
            type=gtype,
            passed=ok,
            detail=f"'{needle}' {'found' if found else 'not found'}",
        )

    if gtype == "files_exist":
        files = [str(f) for f in (raw.get("files") or ())]
        missing = [f for f in files if not (result.workspace / f).is_file()]
        ok = len(missing) == 0
        return GraderResult(
            type=gtype,
            passed=ok,
            detail="all files present" if ok else f"missing: {', '.join(missing)}",
        )

    if gtype == "file_contains":
        rel = str(raw.get("path") or "")
        needle = str(raw.get("text") or "")
        target = result.workspace / rel
        if not target.is_file():
            return GraderResult(type=gtype, passed=False, detail=f"file not found: {rel}")
        body = target.read_text(encoding="utf-8", errors="replace")
        case_sensitive = bool(raw.get("case_sensitive", False))
        found = (needle in body) if case_sensitive else (needle.lower() in body.lower())
        return GraderResult(
            type=gtype,
            passed=found,
            detail=f"'{needle}' {'found' if found else 'not found'} in {rel}",
        )

    if gtype == "receipt_valid":
        if result.receipt_path is None:
            return GraderResult(type=gtype, passed=False, detail="no receipt_path emitted")
        ok, errs = verify_receipt(result.receipt_path)
        return GraderResult(
            type=gtype,
            passed=ok,
            detail="receipt verified" if ok else "; ".join(errs),
        )

    if gtype == "shell":
        cmd = str(raw.get("command") or "").strip()
        if not cmd:
            return GraderResult(type=gtype, passed=False, detail="empty shell command")
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=result.workspace,
            capture_output=True,
            text=True,
            timeout=int(raw.get("timeout", 60)),
        )
        ok = proc.returncode == 0
        out = (proc.stdout or proc.stderr or "").strip().splitlines()
        snippet = out[-1][:120] if out else f"exit={proc.returncode}"
        return GraderResult(type=gtype, passed=ok, detail=f"exit={proc.returncode}: {snippet}")

    if gtype == "rubric":
        criteria = str(raw.get("criteria") or "").strip()
        model = str(raw.get("model") or judge_model).strip()
        combined = "\n\n".join(f"[{k}]\n{v}" for k, v in result.stage_outputs.items())
        judge = Harness(
            model=model,
            system_prompt=(
                "You are a strict evaluation grader. Reply with PASS or FAIL on the first line, "
                "followed by one brief sentence explaining why."
            ),
            tools=None,
            max_steps=1,
        )
        verdict = judge.send(
            f"Criteria:\n{criteria}\n\nWorkflow Output:\n{combined[:8000]}",
            stream=False,
        ).strip()
        first_line = verdict.splitlines()[0].strip().upper() if verdict else ""
        ok = first_line.startswith("PASS")
        return GraderResult(type=gtype, passed=ok, detail=verdict[:160])

    return GraderResult(type=gtype, passed=False, detail=f"unknown grader type '{gtype}'")


def run_eval_suite(
    suite: EvalSuite,
    *,
    default_model: str,
    model_overrides: dict[str, str] | None = None,
    extra_skills: tuple[str, ...] = (),
    judge_model: str | None = None,
    out_path: Path | None = None,
    on_case_start: Callable[[EvalCase, int, int], None] | None = None,
    on_case_end: Callable[[CaseResult], None] | None = None,
) -> EvalReport:
    base_dir = suite.source_path.parent if suite.source_path else Path.cwd()
    wf_path = resolve_workflow_path(suite.workflow, base_dir)
    workflow = load_workflow(wf_path)
    overrides = dict(model_overrides or {})

    started_at = datetime.now(timezone.utc).isoformat()
    suite_t0 = time.monotonic()
    case_results: list[CaseResult] = []
    total_tokens = 0
    total_cost = 0.0

    for idx, case in enumerate(suite.cases, start=1):
        if on_case_start is not None:
            on_case_start(case, idx, len(suite.cases))
        t0 = time.monotonic()
        with TemporaryDirectory(prefix=f"loam_eval_{case.id}_") as tmp:
            work_cwd = Path(tmp).resolve()
            if case.git_init:
                _init_git_repo(work_cwd)

            for rel, content in case.files.items():
                dest = work_cwd / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")

            for note in case.memory:
                append_memory(note, cwd=work_cwd)

            in_path: Path | None = None
            if case.input_file:
                cand = work_cwd / case.input_file
                if cand.is_file():
                    in_path = cand
                else:
                    src_cand = base_dir / case.input_file
                    if src_cand.is_file():
                        in_path = src_cand

            try:
                engine = WorkflowEngine(
                    workflow,
                    default_model=default_model,
                    model_overrides=overrides,
                    extra_skills=extra_skills,
                    stream=False,
                    auto_approve=True,
                )
                res = engine.run(
                    task=case.task,
                    input_path=in_path,
                    cwd=work_cwd,
                    out_dir=work_cwd / "runs",
                    variables={"test_cmd": case.test_cmd} if case.test_cmd else None,
                )
                g_results = [
                    _evaluate_grader(g, res, judge_model=judge_model or default_model)
                    for g in case.graders
                ]
                passed = all(gr.passed for gr in g_results)
                tok = int((res.usage or {}).get("total_tokens") or 0)
                cost = float((res.usage or {}).get("cost_usd") or 0.0)
                cr = CaseResult(
                    case_id=case.id,
                    passed=passed,
                    approved=res.approved,
                    duration_ms=round((time.monotonic() - t0) * 1000.0, 1),
                    total_tokens=tok,
                    cost_usd=round(cost, 8),
                    graders=g_results,
                )
            except Exception as exc:
                cr = CaseResult(
                    case_id=case.id,
                    passed=False,
                    approved=False,
                    duration_ms=round((time.monotonic() - t0) * 1000.0, 1),
                    total_tokens=0,
                    cost_usd=0.0,
                    error=str(exc),
                )

        total_tokens += cr.total_tokens
        total_cost = round(total_cost + cr.cost_usd, 8)
        case_results.append(cr)
        if on_case_end is not None:
            on_case_end(cr)

    report = EvalReport(
        suite_name=suite.name,
        workflow=workflow.name,
        model=default_model,
        model_overrides=overrides,
        started_at=started_at,
        completed_at=datetime.now(timezone.utc).isoformat(),
        total_duration_ms=round((time.monotonic() - suite_t0) * 1000.0, 1),
        total_tokens=total_tokens,
        total_cost_usd=total_cost,
        cases=case_results,
    )
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8")
    return report


def format_eval_report(report: EvalReport) -> str:
    pct = report.pass_rate * 100.0
    lines = [
        f"Eval: {report.suite_name} ({report.passed_count}/{report.total_count} passed — {pct:.1f}%)",
        f"Workflow: {report.workflow} | Model: {report.model}"
        + (f" | Overrides: {report.model_overrides}" if report.model_overrides else ""),
        "",
    ]
    for c in report.cases:
        badge = "PASS" if c.passed else "FAIL"
        dur = f"{c.duration_ms / 1000.0:.2f}s"
        lines.append(
            f"  [{badge}] {c.case_id:30s} {dur:7s} {c.total_tokens:6d} tok  ${c.cost_usd:.6f}"
        )
        if c.error:
            lines.append(f"         error: {c.error}")
        for g in c.graders:
            if not g.passed:
                lines.append(f"         - {g.type}: {g.detail}")
    lines.append("")
    lines.append(
        f"Total: {report.total_duration_ms / 1000.0:.2f}s | "
        f"{report.total_tokens:,} tokens | ${report.total_cost_usd:.6f}"
    )
    return "\n".join(lines)
