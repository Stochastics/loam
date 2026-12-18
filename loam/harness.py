from __future__ import annotations

from collections.abc import Callable
import json
import os
import sys
import time
from typing import Any

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import litellm

from loam.tools import ToolRegistry

_TRANSIENT_ERROR_NAMES = {
    "Timeout",
    "APITimeoutError",
    "MidStreamFallbackError",
    "APIConnectionError",
    "RateLimitError",
    "ServiceUnavailableError",
    "InternalServerError",
    "BadGatewayError",
    "ReadTimeout",
}

_TRANSIENT_ERROR_SUBSTRINGS = (
    "please try again",
    "upstream error",
    "overloaded",
    "temporarily unavailable",
    "performance limit",
    "timed out",
)


def _is_retryable_error(exc: Exception) -> bool:
    for cls in type(exc).__mro__:
        if cls.__name__ in _TRANSIENT_ERROR_NAMES:
            return True
    msg = str(exc).lower()
    if any(cls.__name__ == "APIError" for cls in type(exc).__mro__) and any(
        sub in msg for sub in _TRANSIENT_ERROR_SUBSTRINGS
    ):
        return True
    return False


def _extract_usage_and_cost(
    model: str,
    *,
    response: Any = None,
    usage_obj: Any = None,
) -> dict[str, Any]:
    """Safely extract prompt/completion tokens and estimated USD cost from a LiteLLM response."""
    usage = usage_obj if usage_obj is not None else getattr(response, "usage", None)
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    if usage is not None:
        if isinstance(usage, dict):
            prompt_tokens = int(usage.get("prompt_tokens") or 0)
            completion_tokens = int(usage.get("completion_tokens") or 0)
            total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
        else:
            prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
            completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
            total_tokens = int(getattr(usage, "total_tokens", 0) or (prompt_tokens + completion_tokens))

    cost_usd = 0.0
    if response is not None:
        try:
            cost_usd = float(litellm.completion_cost(completion_response=response) or 0.0)
        except Exception:
            cost_usd = 0.0
    if cost_usd == 0.0 and (prompt_tokens > 0 or completion_tokens > 0):
        try:
            p_cost, c_cost = litellm.cost_per_token(
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            cost_usd = float((p_cost or 0.0) + (c_cost or 0.0))
        except Exception:
            cost_usd = 0.0

    resp_model = getattr(response, "model", None) if response is not None else None
    return {
        "model": str(resp_model or model),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cost_usd": round(cost_usd, 8),
    }


DEFAULT_SYSTEM_PROMPT = (
    "You are a helpful, concise CLI assistant running in the user's terminal. "
    "Use the provided tools when you need to inspect files, edit code, or run commands. "
    "Answer clearly and directly."
)


class Harness:
    """Minimal model-agnostic agentic loop backed by LiteLLM."""

    def __init__(
        self,
        model: str,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        tools: ToolRegistry | None = None,
        max_steps: int = 12,
        max_tokens: int | None = None,
        timeout: float = 180.0,
        max_retries: int = 4,
        api_base: str | None = None,
    ) -> None:
        self.model = model
        self.system_prompt = system_prompt
        self.tools = tools
        self.max_steps = max_steps
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.max_retries = max_retries
        self.api_base = api_base or os.environ.get("LOAM_API_BASE") or None
        self.messages: list[dict[str, Any]] = []
        self.last_usage: dict[str, Any] = {}
        self.total_usage: dict[str, Any] = {
            "llm_calls": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
            "latency_ms": 0.0,
        }
        self.reset()

    def reset(self) -> None:
        """Clear conversation history, keeping the system prompt."""
        self.messages = []
        if self.system_prompt:
            self.messages.append({"role": "system", "content": self.system_prompt})

    def send(
        self,
        user_input: str,
        *,
        stream: bool = True,
        on_delta: Callable[[str], None] | None = None,
        on_tool_call: Callable[[str, dict[str, Any]], None] | None = None,
        on_tool_result: Callable[[str, str], None] | None = None,
        confirm_tool: Callable[[str, dict[str, Any]], bool] | None = None,
        on_wait_start: Callable[[], None] | None = None,
        on_wait_end: Callable[[], None] | None = None,
        on_llm_call: Callable[[dict[str, Any]], None] | None = None,
    ) -> str:
        """Send a user message, run any tool calls in a loop, and return the final reply."""
        checkpoint = len(self.messages)
        self.messages.append({"role": "user", "content": user_input})

        def _handle_delta(text: str) -> None:
            if on_wait_end is not None:
                on_wait_end()
            if on_delta is not None:
                on_delta(text)

        delta_cb = _handle_delta if (on_delta is not None or on_wait_end is not None) else None

        final_reply = ""
        try:
            for _ in range(self.max_steps):
                if on_wait_start is not None:
                    on_wait_start()
                call_t0 = time.monotonic()
                try:
                    assistant_msg, call_usage = self._complete_with_retry(
                        stream=stream,
                        on_delta=delta_cb,
                        on_wait_start=on_wait_start,
                        on_wait_end=on_wait_end,
                    )
                finally:
                    if on_wait_end is not None:
                        on_wait_end()

                latency_ms = round((time.monotonic() - call_t0) * 1000.0, 1)
                call_meta = {
                    **call_usage,
                    "latency_ms": latency_ms,
                    "response_chars": len(assistant_msg.get("content") or ""),
                    "tool_calls": [
                        tc["function"]["name"] for tc in (assistant_msg.get("tool_calls") or [])
                    ],
                }
                self.last_usage = call_meta
                self.total_usage["llm_calls"] += 1
                self.total_usage["prompt_tokens"] += call_meta["prompt_tokens"]
                self.total_usage["completion_tokens"] += call_meta["completion_tokens"]
                self.total_usage["total_tokens"] += call_meta["total_tokens"]
                self.total_usage["cost_usd"] = round(
                    self.total_usage["cost_usd"] + call_meta["cost_usd"], 8
                )
                self.total_usage["latency_ms"] = round(
                    self.total_usage["latency_ms"] + latency_ms, 1
                )
                if on_llm_call is not None:
                    on_llm_call(call_meta)

                tool_calls = assistant_msg.get("tool_calls") or []
                if not tool_calls and not (assistant_msg.get("content") or "").strip():
                    assistant_msg["content"] = "(empty response)"
                self.messages.append(assistant_msg)
                final_reply = assistant_msg.get("content") or ""

                if not tool_calls or self.tools is None:
                    return final_reply

                for tc in tool_calls:
                    fn = tc["function"]
                    name = fn["name"]
                    raw_args = fn.get("arguments") or "{}"

                    try:
                        parsed_args = json.loads(raw_args)
                        if not isinstance(parsed_args, dict):
                            raise ValueError("Tool arguments must be a JSON object.")
                    except Exception as exc:
                        result = (
                            f"Error: invalid JSON arguments for '{name}': {exc}. "
                            "(If truncated by max_tokens, keep the call smaller or split into smaller edits.)"
                        )
                        if on_tool_result is not None:
                            on_tool_result(name, result)
                        self.messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc["id"],
                                "name": name,
                                "content": result,
                            }
                        )
                        continue

                    if on_tool_call is not None:
                        on_tool_call(name, parsed_args)

                    tool = self.tools.get(name)
                    if (
                        tool is not None
                        and tool.requires_confirmation
                        and confirm_tool is not None
                        and not confirm_tool(name, parsed_args)
                    ):
                        result = "Tool execution denied by user."
                    else:
                        result = self.tools.execute(name, parsed_args)

                    if on_tool_result is not None:
                        on_tool_result(name, result)

                    self.messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "name": name,
                            "content": result,
                        }
                    )

            return final_reply
        except Exception:
            del self.messages[checkpoint:]
            raise

    def _completion_kwargs(self, *, stream: bool) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": self.messages,
            "stream": stream,
            "timeout": self.timeout,
        }
        if self.max_tokens is not None:
            kwargs["max_tokens"] = self.max_tokens
        if self.api_base:
            kwargs["api_base"] = self.api_base
        if self.tools is not None:
            schemas = self.tools.schemas()
            if schemas:
                kwargs["tools"] = schemas
        return kwargs

    def _complete_with_retry(
        self,
        *,
        stream: bool,
        on_delta: Callable[[str], None] | None = None,
        on_wait_start: Callable[[], None] | None = None,
        on_wait_end: Callable[[], None] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        use_stream = stream
        attempts = max(1, self.max_retries + 1)
        for attempt in range(attempts):
            try:
                if use_stream:
                    msg, usage = self._complete_stream(on_delta=on_delta)
                else:
                    msg, usage = self._complete_sync()
                    if stream and on_delta is not None and msg.get("content"):
                        on_delta(msg["content"])

                has_content = bool((msg.get("content") or "").strip())
                has_tools = bool(msg.get("tool_calls"))
                if not has_content and not has_tools and attempt < attempts - 1:
                    use_stream = False
                    delay = min(2.0 ** (attempt + 1), 8.0)
                    if on_wait_end is not None:
                        on_wait_end()
                    sys.stderr.write(
                        f"\n[retry {attempt + 1}/{self.max_retries}] Empty provider response — "
                        f"retrying in {delay:.0f}s (stream=False)...\n"
                    )
                    sys.stderr.flush()
                    time.sleep(delay)
                    if on_wait_start is not None:
                        on_wait_start()
                    continue
                return msg, usage
            except Exception as exc:
                if attempt >= attempts - 1 or not _is_retryable_error(exc):
                    raise
                delay = min(2.0 ** (attempt + 1), 16.0)
                if use_stream:
                    use_stream = False
                if on_wait_end is not None:
                    on_wait_end()
                sys.stderr.write(
                    f"\n[retry {attempt + 1}/{self.max_retries}] {type(exc).__name__} — "
                    f"retrying in {delay:.0f}s (stream={use_stream})...\n"
                )
                sys.stderr.flush()
                time.sleep(delay)
                if on_wait_start is not None:
                    on_wait_start()
        raise RuntimeError("Unreachable retry loop exit")

    def _complete_sync(self) -> tuple[dict[str, Any], dict[str, Any]]:
        response = litellm.completion(**self._completion_kwargs(stream=False))
        message = response.choices[0].message
        content = getattr(message, "content", None) or ""
        raw_calls = getattr(message, "tool_calls", None) or []

        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": content if (content or not raw_calls) else None,
        }
        if raw_calls:
            assistant_msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": getattr(tc, "type", "function") or "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments or "{}",
                    },
                }
                for tc in raw_calls
            ]
        usage = _extract_usage_and_cost(self.model, response=response)
        return assistant_msg, usage

    def _complete_stream(
        self,
        on_delta: Callable[[str], None] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        content_chunks: list[str] = []
        tool_calls_by_index: dict[int, dict[str, Any]] = {}
        last_usage_obj: Any = None
        last_chunk: Any = None

        response = litellm.completion(**self._completion_kwargs(stream=True))
        for chunk in response:
            last_chunk = chunk
            chunk_usage = getattr(chunk, "usage", None)
            if chunk_usage is not None:
                last_usage_obj = chunk_usage
            choices = getattr(chunk, "choices", None)
            if not choices:
                continue
            delta = choices[0].delta

            text = getattr(delta, "content", None)
            if text:
                content_chunks.append(text)
                if on_delta is not None:
                    on_delta(text)

            delta_calls = getattr(delta, "tool_calls", None) or []
            for tc in delta_calls:
                idx = getattr(tc, "index", 0)
                if idx is None:
                    idx = 0
                entry = tool_calls_by_index.setdefault(
                    idx,
                    {
                        "id": "",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    },
                )
                tc_id = getattr(tc, "id", None)
                if tc_id:
                    entry["id"] = tc_id
                fn = getattr(tc, "function", None)
                if fn is not None:
                    fn_name = getattr(fn, "name", None)
                    if fn_name:
                        entry["function"]["name"] += fn_name
                    fn_args = getattr(fn, "arguments", None)
                    if fn_args:
                        entry["function"]["arguments"] += fn_args

        content_text = "".join(content_chunks)
        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": content_text if (content_text or not tool_calls_by_index) else None,
        }
        if tool_calls_by_index:
            assistant_msg["tool_calls"] = [
                tool_calls_by_index[idx] for idx in sorted(tool_calls_by_index)
            ]
        usage = _extract_usage_and_cost(self.model, response=last_chunk, usage_obj=last_usage_obj)
        return assistant_msg, usage
