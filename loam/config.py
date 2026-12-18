from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
from typing import Any

import yaml

from loam.mcp import MCPServerConfig
from loam.tools import ALL_TOOL_NAMES, load_plugin_tools

PRESETS_DIR = Path(__file__).resolve().parent / "presets"
USER_CONFIG_PATH = Path.home() / ".config" / "loam" / "config.json"


@dataclass(frozen=True)
class AgentConfig:
    id: str
    role: str
    prompt: str
    model: str | None = None
    api_base: str | None = None
    tools: tuple[str, ...] = ("list_files", "glob_files", "grep_files", "read_file")
    max_steps: int = 12
    skills: tuple[str, ...] = ()
    mcp_servers: tuple[str, ...] = ()


@dataclass(frozen=True)
class StageConfig:
    id: str
    type: str  # single | debate | gate | parallel_review
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkflowConfig:
    name: str
    description: str
    category: str
    workspace: str  # cwd | run_dir
    strict_workspace: bool
    default_model: str | None
    interactive_agent: str | None
    input_mode: str | None  # None | csv | file | git_diff
    agents: dict[str, AgentConfig]
    stages: tuple[StageConfig, ...]
    artifacts: tuple[str, ...] = ()
    memory_enabled: bool = True
    memory_files: tuple[str, ...] = ()
    memory_namespace: str | None = None
    skills: tuple[str, ...] = ()
    mcp_servers: tuple[MCPServerConfig, ...] = ()
    source_path: Path | None = None


def load_user_config() -> dict[str, Any]:
    if not USER_CONFIG_PATH.exists():
        return {}
    try:
        data = json.loads(USER_CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_user_config(data: dict[str, Any]) -> None:
    USER_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    USER_CONFIG_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def resolve_default_model(cli_model: str | None = None, workflow_default: str | None = None) -> str | None:
    user_cfg = load_user_config()
    return (
        cli_model
        or os.environ.get("LOAM_MODEL")
        or os.environ.get("HARNESS_MODEL")
        or os.environ.get("LITELLM_MODEL")
        or user_cfg.get("default_model")
        or workflow_default
    )


def list_builtin_presets() -> list[Path]:
    if not PRESETS_DIR.exists():
        return []
    return sorted(PRESETS_DIR.glob("*.yaml"))


def list_local_workflows(cwd: Path | None = None) -> list[Path]:
    base = (cwd or Path.cwd()) / ".loam"
    if not base.exists():
        return []
    return sorted(base.glob("*.yaml"))


def resolve_workflow_path(name_or_path: str, cwd: Path | None = None) -> Path:
    candidate = Path(name_or_path).expanduser()
    if candidate.is_file():
        return candidate.resolve()

    stem = name_or_path[:-5] if name_or_path.endswith(".yaml") else name_or_path
    local = (cwd or Path.cwd()) / ".loam" / f"{stem}.yaml"
    if local.is_file():
        return local.resolve()

    builtin = PRESETS_DIR / f"{stem}.yaml"
    if builtin.is_file():
        return builtin.resolve()

    available = ", ".join(p.stem for p in list_builtin_presets())
    raise FileNotFoundError(
        f"Workflow '{name_or_path}' not found. Built-in presets: {available}"
    )


def _load_prompt_text(raw_prompt: str, base_dir: Path | None) -> str:
    text = str(raw_prompt or "").strip()
    if base_dir is not None and "\n" not in text and text.endswith((".md", ".txt")):
        p = (base_dir / text).resolve()
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()
    return text


def _parse_mcp_servers(raw: Any) -> tuple[MCPServerConfig, ...]:
    if not raw or not isinstance(raw, dict):
        return ()
    out: list[MCPServerConfig] = []
    for name, cfg in raw.items():
        if not isinstance(cfg, dict) or not cfg.get("command"):
            continue
        out.append(
            MCPServerConfig(
                name=str(name).strip(),
                command=str(cfg["command"]).strip(),
                args=tuple(str(a) for a in (cfg.get("args") or ())),
                env={str(k): str(v) for k, v in (cfg.get("env") or {}).items()},
                requires_confirmation=bool(cfg.get("requires_confirmation", False)),
                timeout=float(cfg.get("timeout", 30.0)),
            )
        )
    return tuple(out)


def load_workflow(path: Path) -> WorkflowConfig:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Workflow YAML must be a mapping: {path}")

    name = str(data.get("name") or path.stem).strip()
    description = str(data.get("description") or "").strip()
    category = str(data.get("category") or "custom").strip()
    workspace = str(data.get("workspace") or "cwd").strip()
    if workspace not in {"cwd", "run_dir"}:
        raise ValueError(f"Invalid workspace mode '{workspace}' in {path} (use 'cwd' or 'run_dir').")

    strict_workspace = bool(data.get("strict_workspace", True))
    defaults = data.get("defaults") or {}
    default_model = defaults.get("model") if isinstance(defaults, dict) else None
    interactive_agent = data.get("interactive_agent")
    input_mode = data.get("input_mode")

    raw_agents = data.get("agents") or {}
    if not isinstance(raw_agents, dict) or not raw_agents:
        raise ValueError(f"Workflow '{name}' must define at least one agent under 'agents:'.")

    plugin_names: set[str] = set()
    for candidate_root in dict.fromkeys([path.resolve().parent, Path.cwd().resolve()]):
        for pt in load_plugin_tools(candidate_root):
            plugin_names.add(pt.name)
    known_tools = ALL_TOOL_NAMES | plugin_names

    agents: dict[str, AgentConfig] = {}
    for agent_id, cfg in raw_agents.items():
        if not isinstance(cfg, dict):
            raise ValueError(f"Agent '{agent_id}' in {path} must be a mapping.")
        tools_list = tuple(cfg.get("tools") or ("list_files", "glob_files", "grep_files", "read_file"))
        unknown = [t for t in tools_list if t not in known_tools]
        if unknown:
            raise ValueError(f"Agent '{agent_id}' references unknown tool(s): {', '.join(unknown)}")
        agents[str(agent_id)] = AgentConfig(
            id=str(agent_id),
            role=str(cfg.get("role") or agent_id.replace("_", " ").title()),
            prompt=_load_prompt_text(cfg.get("prompt", ""), path.parent),
            model=cfg.get("model"),
            api_base=str(cfg["api_base"]).strip() if cfg.get("api_base") else None,
            tools=tools_list,
            max_steps=int(cfg.get("max_steps", 12)),
            skills=tuple(str(s) for s in (cfg.get("skills") or ())),
            mcp_servers=tuple(str(m) for m in (cfg.get("mcp_servers") or ())),
        )

    raw_stages = data.get("stages") or []
    if not isinstance(raw_stages, list) or not raw_stages:
        raise ValueError(f"Workflow '{name}' must define at least one stage under 'stages:'.")

    valid_stage_types = {"single", "debate", "gate", "parallel_review", "checkpoint"}
    stages: list[StageConfig] = []
    for idx, st in enumerate(raw_stages):
        if not isinstance(st, dict):
            raise ValueError(f"Stage #{idx + 1} in {path} must be a mapping.")
        st_type = str(st.get("type") or "").strip()
        if st_type not in valid_stage_types:
            raise ValueError(
                f"Stage #{idx + 1} has invalid type '{st_type}' (choose from {sorted(valid_stage_types)})."
            )
        st_id = str(st.get("id") or f"stage_{idx + 1}")
        stages.append(StageConfig(id=st_id, type=st_type, raw=st))

    artifacts = tuple(str(a) for a in (data.get("artifacts") or ()))

    raw_mem = data.get("memory", True)
    if isinstance(raw_mem, dict):
        memory_enabled = bool(raw_mem.get("enabled", True))
        memory_files = tuple(str(f) for f in (raw_mem.get("files") or ()))
        raw_ns = raw_mem.get("namespace")
        memory_namespace = str(raw_ns).strip() if raw_ns else None
    else:
        memory_enabled = bool(raw_mem)
        memory_files = ()
        memory_namespace = None

    skills = tuple(str(s) for s in (data.get("skills") or ()))
    mcp_servers = _parse_mcp_servers(data.get("mcp_servers"))

    return WorkflowConfig(
        name=name,
        description=description,
        category=category,
        workspace=workspace,
        strict_workspace=strict_workspace,
        default_model=str(default_model) if default_model else None,
        interactive_agent=str(interactive_agent) if interactive_agent else None,
        input_mode=str(input_mode) if input_mode else None,
        agents=agents,
        stages=tuple(stages),
        artifacts=artifacts,
        memory_enabled=memory_enabled,
        memory_files=memory_files,
        memory_namespace=memory_namespace,
        skills=skills,
        mcp_servers=mcp_servers,
        source_path=path.resolve(),
    )
