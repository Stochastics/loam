from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import queue
import subprocess
import threading
import time
from typing import Any

from loam.tools import Tool, ToolRegistry


@dataclass(frozen=True)
class MCPServerConfig:
    name: str
    command: str
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    requires_confirmation: bool = False
    timeout: float = 30.0


class StdioMCPClient:
    """Minimal, zero-dependency JSON-RPC 2.0 MCP client over stdio."""

    def __init__(self, config: MCPServerConfig, *, cwd: Path | None = None, timeout: float | None = None) -> None:
        self.config = config
        self.cwd = cwd or Path.cwd()
        self.timeout = config.timeout if timeout is None else timeout
        self._proc: subprocess.Popen[str] | None = None
        self._req_id = 0
        self._stdout_queue: queue.Queue[str | None] = queue.Queue()
        self._reader_thread: threading.Thread | None = None

    def _read_stdout_loop(self, proc: subprocess.Popen[str]) -> None:
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                self._stdout_queue.put(line)
        except Exception:
            pass
        finally:
            self._stdout_queue.put(None)

    def start(self) -> None:
        if self._proc is not None:
            return
        env = {**os.environ, **{k: str(v) for k, v in self.config.env.items()}}
        try:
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
        except OSError as exc:
            raise RuntimeError(
                f"Failed to start MCP server '{self.config.name}' "
                f"(command: {self.config.command!r}): {exc}"
            ) from exc

        self._stdout_queue = queue.Queue()
        self._reader_thread = threading.Thread(
            target=self._read_stdout_loop,
            args=(self._proc,),
            daemon=True,
        )
        self._reader_thread.start()

        try:
            self._request(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "loam", "version": "0.1.0"},
                },
            )
            self._notify("notifications/initialized", {})
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        proc = self._proc
        if proc is None:
            return
        self._proc = None
        try:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                proc.kill()
                proc.wait(timeout=2)
        except Exception:
            pass
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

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
        try:
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            raise RuntimeError(f"MCP server '{self.config.name}' failed to receive '{method}': {exc}") from exc

        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(
                    f"MCP server '{self.config.name}' timed out after {self.timeout:.1f}s waiting for '{method}'."
                )
            try:
                line = self._stdout_queue.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError(
                    f"MCP server '{self.config.name}' timed out after {self.timeout:.1f}s waiting for '{method}'."
                ) from exc

            if line is None:
                err_out = ""
                if self._proc.stderr:
                    try:
                        err_out = self._proc.stderr.read().strip()
                    except Exception:
                        err_out = ""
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
        try:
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
        except Exception:
            self.close_all()
            raise
        return list(self._tools)

    def register_into(self, registry: ToolRegistry) -> None:
        for tool in self._tools:
            registry.register(tool)

    def close_all(self) -> None:
        for client in self._clients.values():
            client.close()
        self._clients.clear()
        self._tools.clear()
