"""Main agent loop: sends messages to Ollama, dispatches tool calls."""

from __future__ import annotations

import json
import logging

from agent.ollama_client import OllamaClient
from agent.prompts import SYSTEM_PROMPT
from agent.tools import TOOL_DEFINITIONS, _set_state, dispatch_tool

logger = logging.getLogger(__name__)


def run_agent(
    input_file: str,
    model: str = "qwen2.5-coder:7b",
    host: str = "http://localhost:11434",
    max_iterations: int = 40,
) -> dict:
    """Run the Interest Rate Swap pricing agent on an input file.

    Args:
        input_file: Path to the input .xlsx file.
        model: Ollama model name.
        host: Ollama server URL.
        max_iterations: Safety limit on agent loop iterations.

    Returns:
        dict with 'final_message' and 'history'.

    Raises:
        RuntimeError: If the agent exceeds max_iterations or Ollama is unavailable.
    """
    _set_state({})  # reset session state

    client = OllamaClient(model=model, host=host)
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": (
                f"Process the file at {input_file!r} and produce a pricing report. "
                "Save the Excel output to 'outputs/results.xlsx' and the PDF to 'outputs/report.pdf'."
            ),
        },
    ]

    logger.info("Agent starting. Model=%s, file=%s", model, input_file)

    for iteration in range(max_iterations):
        logger.info("--- Iteration %d ---", iteration + 1)

        response = client.chat(messages, tools=TOOL_DEFINITIONS)
        msg = response.get("message", {})
        messages.append(msg)

        tool_calls = msg.get("tool_calls", [])

        if not tool_calls:
            final_content = msg.get("content", "")
            logger.info("Agent finished (no more tool calls). Final message length: %d chars", len(final_content))
            return {"final_message": final_content, "history": messages}

        for call in tool_calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            arguments = fn.get("arguments", {})

            logger.info("Tool call: %s(%s)", name, _summarise_args(arguments))

            result = dispatch_tool(name, arguments)

            if "error" in result:
                logger.warning("Tool '%s' returned error: %s", name, result["error"])
            else:
                logger.info("Tool '%s' succeeded.", name)

            messages.append({
                "role": "tool",
                "content": json.dumps(result),
            })

    raise RuntimeError(
        f"Agent exceeded {max_iterations} iterations without finishing. "
        "Check the system prompt and tool definitions."
    )


def _summarise_args(arguments: dict | str) -> str:
    if isinstance(arguments, str):
        return arguments[:120]
    try:
        s = json.dumps(arguments)
        return s[:120] + ("..." if len(s) > 120 else "")
    except Exception:
        return str(arguments)[:120]
