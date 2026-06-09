"""Base class for all specialist agents."""

from __future__ import annotations

import json
import logging

from multi_agent.ollama_client import OllamaClient

logger = logging.getLogger(__name__)


class BaseAgent:
    """Shared LLM tool-calling loop for specialist agents.

    Each subclass provides:
    - name: agent identifier used in logs and token tracking
    - system_prompt: focused prompt for this specialist
    - tools: JSON schemas for Ollama
    - tool_dispatch: {"tool_name": callable}
    """

    def __init__(
        self,
        name: str,
        system_prompt: str,
        tools: list[dict],
        tool_dispatch: dict[str, callable],
        model: str = "qwen2.5-coder:7b",
    ):
        self.name = name
        self.system_prompt = system_prompt
        self.tools = tools
        self.tool_dispatch = tool_dispatch
        self.client = OllamaClient(model=model)

    def run(self, initial_user_message: str, max_iterations: int = 20) -> dict:
        """Run the agent's tool-calling loop.

        Args:
            initial_user_message: The task to perform, including any state slice.
            max_iterations: Safety cap on LLM iterations.

        Returns:
            dict with:
              - final_message: the agent's concluding text
              - results: structured data built up during tool calls (agent-specific)
              - token_usage: {"prompt": int, "completion": int, "calls": int}
              - history: full conversation for debugging
              - error: set to True if max_iterations exceeded
        """
        messages: list[dict] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": initial_user_message},
        ]
        token_usage = {"prompt": 0, "completion": 0, "calls": 0}
        results: dict = {}

        logger.info("[%s] Starting. Initial message length: %d chars", self.name, len(initial_user_message))

        for iteration in range(max_iterations):
            logger.info("[%s] Iteration %d", self.name, iteration + 1)

            response = self.client.chat(messages, tools=self.tools, agent_name=self.name)
            msg = response["message"]
            tokens = response["tokens"]
            messages.append(msg)

            token_usage["prompt"] += tokens["prompt"]
            token_usage["completion"] += tokens["completion"]
            token_usage["calls"] += 1

            tool_calls = msg.get("tool_calls") or _parse_content_tool_calls(msg.get("content", ""))

            if not tool_calls:
                final_content = msg.get("content", "")
                logger.info("[%s] Done after %d iteration(s). tokens=%s", self.name, iteration + 1, token_usage)
                return {
                    "final_message": final_content,
                    "results": results,
                    "token_usage": token_usage,
                    "history": messages,
                    "error": False,
                }

            for call in tool_calls:
                fn = call.get("function", {})
                tool_name = fn.get("name", "")
                arguments = fn.get("arguments", {})

                logger.info("[%s] Tool call: %s(%s)", self.name, tool_name, _summarise(arguments))

                tool_result = self._dispatch(tool_name, arguments)

                if "error" in tool_result:
                    logger.warning("[%s] Tool '%s' error: %s", self.name, tool_name, tool_result["error"])
                else:
                    logger.info("[%s] Tool '%s' OK.", self.name, tool_name)
                    self._absorb_result(tool_name, tool_result, results)

                messages.append({
                    "role": "tool",
                    "content": json.dumps(tool_result),
                })

        logger.error("[%s] Exceeded max_iterations=%d", self.name, max_iterations)
        return {
            "final_message": "",
            "results": results,
            "token_usage": token_usage,
            "history": messages,
            "error": True,
        }

    def _dispatch(self, name: str, arguments: dict | str) -> dict:
        """Dispatch a tool call by name."""
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError as e:
                return {"error": f"Invalid JSON arguments for {name}: {e}"}

        fn = self.tool_dispatch.get(name)
        if fn is None:
            return {"error": f"Unknown tool: {name!r}. Available: {list(self.tool_dispatch)}"}

        try:
            return fn(**arguments)
        except Exception as e:
            return {"error": f"Tool '{name}' raised {type(e).__name__}: {e}"}

    def _absorb_result(self, tool_name: str, tool_result: dict, results: dict) -> None:
        """Merge a tool result into the agent's running results dict.

        Subclasses can override for structured extraction. Default: store by tool name.
        """
        results[tool_name] = tool_result


def _parse_content_tool_calls(content: str) -> list[dict]:
    """Fallback: parse tool calls embedded in content as JSON.

    qwen2.5-coder:7b sometimes puts tool calls in the content field as
    JSON (possibly wrapped in markdown code fences) instead of the structured
    tool_calls field. Handles:
    - Raw JSON object {"name": ..., "arguments": ...}
    - JSON array of such objects
    - Multiple JSON objects separated by blank lines
    - Markdown code-fenced blocks: ```json ... ```
    """
    if not content:
        return []

    def _normalise(obj: dict) -> dict | None:
        if isinstance(obj, dict) and "name" in obj:
            return {"function": {"name": obj["name"], "arguments": obj.get("arguments", {})}}
        return None

    def _try_parse_block(block: str) -> dict | None:
        block = block.strip()
        if not block:
            return None
        try:
            obj = json.loads(block)
            return _normalise(obj)
        except json.JSONDecodeError:
            return None

    # Step 1: extract JSON from markdown code fences if present, else use raw content.
    import re
    fenced = re.findall(r"```(?:json)?\s*(.*?)```", content, re.DOTALL)
    blocks = fenced if fenced else [content]

    calls = []
    for raw_block in blocks:
        raw_block = raw_block.strip()
        if not raw_block:
            continue

        # Try single parse first
        call = _try_parse_block(raw_block)
        if call:
            calls.append(call)
            continue

        # Try as array
        try:
            parsed = json.loads(raw_block)
            if isinstance(parsed, list):
                calls.extend(c for c in (_normalise(item) for item in parsed) if c)
                continue
        except json.JSONDecodeError:
            pass

        # Try splitting on blank lines, then single newlines
        for sep in ("\n\n", "\n"):
            sub_calls = []
            for sub in raw_block.split(sep):
                call = _try_parse_block(sub)
                if call:
                    sub_calls.append(call)
            if sub_calls:
                calls.extend(sub_calls)
                break

    return calls


def _summarise(arguments: dict | str) -> str:
    if isinstance(arguments, str):
        return arguments[:120]
    try:
        s = json.dumps(arguments)
        return s[:120] + ("..." if len(s) > 120 else "")
    except Exception:
        return str(arguments)[:120]
