from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import subprocess
from typing import Any

from loam.tools import Tool, ToolRegistry


@dataclass(frozen=True)
class MCPServerConfig:
    name: str
    command: str
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    requires_confirmation: bool = False


class StdioMCPClient:
    """Minimal, zero-dependency JSON-RPC 2.0 MCP client over stdio."""

    def __init__(self, config: MCPServerConfig, *, cwd: Path | None = None, timeout: float = 30.0) -> None:
        self.config = config
        self.cwd = cwd or Path.cwd()
        self.timeout = timeout
        self._proc: subprocess.Popen[str] | None = None
        self._req_id = 0

    def start(self) -> None:
        if self._proc is not None:
            return
        env = {**os.environ, **{k: str(v) for k, v in self.config.env.items()}}
        self._proc = subprocess.Popen(
            [self.config.command, *self.config.args],
            cwd=self.cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "loam", "version": "0.1.0"},
            },
        )
        self._notify("notifications/initialized", {})

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            for stream in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        finally:
            self._proc = None

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise RuntimeError("MCP server is not running.")
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        self._proc.stdin.write(json.dumps(payload) + "\n")
        self._proc.stdin.flush()

    def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError("MCP server is not running.")
        self._req_id += 1
        req_id = self._req_id
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        self._proc.stdin.write(json.dumps(payload) + "\n")
        self._proc.stdin.flush()

        while True:
            line = self._proc.stdout.readline()
            if not line:
                err_out = ""
                if self._proc.stderr:
                    err_out = self._proc.stderr.read().strip()
                raise RuntimeError(
                    f"MCP server '{self.config.name}' closed stdout unexpectedly."
                    + (f" stderr: {err_out}" if err_out else "")
                )
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") != req_id:
                continue
            if "error" in msg and msg["error"] is not None:
                raise RuntimeError(f"MCP error ({self.config.name}/{method}): {msg['error']}")
            return msg.get("result") or {}

    def list_tools(self) -> list[dict[str, Any]]:
        res = self._request("tools/list", {})
        tools = res.get("tools") or []
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        res = self._request("tools/call", {"name": name, "arguments": arguments})
        content = res.get("content") or []
        if isinstance(content, list):
            chunks: list[str] = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    chunks.append(str(item.get("text") or ""))
                else:
                    chunks.append(json.dumps(item, ensure_ascii=False))
            return "\n".join(chunks).strip() or "(empty MCP tool output)"
        return json.dumps(res, ensure_ascii=False)


class MCPManager:
    """Lifecycle manager that starts configured MCP servers and registers their tools."""

    def __init__(self, servers: tuple[MCPServerConfig, ...], *, cwd: Path) -> None:
        self.servers = servers
        self.cwd = cwd
        self._clients: dict[str, StdioMCPClient] = {}
        self._tools: list[Tool] = []

    def start_all(self) -> list[Tool]:
        for cfg in self.servers:
            client = StdioMCPClient(cfg, cwd=self.cwd)
            client.start()
            self._clients[cfg.name] = client
            for spec in client.list_tools():
                raw_name = str(spec.get("name") or "").strip()
                if not raw_name:
                    continue
                tool_name = f"mcp_{cfg.name}_{raw_name}"
                desc = str(spec.get("description") or f"MCP tool '{raw_name}' from server '{cfg.name}'.").strip()
                schema = spec.get("inputSchema") or {"type": "object", "properties": {}}

                def _make_handler(c: StdioMCPClient, rn: str):
                    return lambda **kwargs: c.call_tool(rn, kwargs)

                self._tools.append(
                    Tool(
                        name=tool_name,
                        description=f"[MCP:{cfg.name}] {desc}",
                        parameters=schema,
                        handler=_make_handler(client, raw_name),
                        requires_confirmation=cfg.requires_confirmation,
                    )
                )
        return list(self._tools)

    def register_into(self, registry: ToolRegistry) -> None:
        for tool in self._tools:
            registry.register(tool)

    def close_all(self) -> None:
        for client in self._clients.values():
            client.close()
        self._clients.clear()
        self._tools.clear()
