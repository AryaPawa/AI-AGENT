"""Structured handoff logger: stdout + JSON file."""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime

from multi_agent.state import HandoffRecord, PricingRequest

logger = logging.getLogger(__name__)

_JSON_LOG_PATH = "handoff_log.json"
_json_records: list[dict] = []


def set_log_path(path: str) -> None:
    """Override the default JSON log file location."""
    global _JSON_LOG_PATH
    _JSON_LOG_PATH = path


def log_handoff(record: HandoffRecord, token_usage: dict | None = None) -> None:
    """Write a handoff record to stdout and append to the JSON log.

    Args:
        record: The HandoffRecord to log.
        token_usage: Optional token usage dict for the agent that just returned.
                     E.g. {"prompt": 123, "completion": 45, "calls": 2}
    """
    ts = record.timestamp.strftime("%H:%M:%S")
    line = (
        f"[{ts}] HANDOFF: {record.from_agent} → {record.to_agent} "
        f"| state: {record.state_before.value} → {record.state_after.value} "
        f'| "{record.payload_summary}"'
    )
    if token_usage:
        line += (
            f" | tokens: {token_usage.get('prompt', 0)}p "
            f"+ {token_usage.get('completion', 0)}c "
            f"({token_usage.get('calls', 0)} calls)"
        )
    print(line)
    logger.info(line)

    entry = {
        "timestamp": record.timestamp.isoformat(),
        "from_agent": record.from_agent,
        "to_agent": record.to_agent,
        "state_before": record.state_before.value,
        "state_after": record.state_after.value,
        "payload_summary": record.payload_summary,
        "token_usage": token_usage or {},
    }
    _json_records.append(entry)
    _flush_json()


def _flush_json() -> None:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(_JSON_LOG_PATH)), exist_ok=True)
        with open(_JSON_LOG_PATH, "w") as f:
            json.dump(_json_records, f, indent=2)
    except Exception as e:
        logger.warning("Failed to write handoff_log.json: %s", e)


def reset_log(path: str | None = None) -> None:
    """Clear the in-memory log and optionally set a new path."""
    _json_records.clear()
    if path:
        set_log_path(path)


def merge_tokens(request: PricingRequest, agent_name: str, token_usage: dict) -> None:
    """Accumulate agent token usage into the PricingRequest.

    Args:
        request: The live PricingRequest.
        agent_name: Name of the agent ("parser", "pricer", "reporter").
        token_usage: Dict with "prompt", "completion", "calls" keys.
    """
    by_agent = request.token_usage.setdefault("by_agent", {})
    entry = by_agent.setdefault(agent_name, {"prompt": 0, "completion": 0, "calls": 0})
    entry["prompt"] += token_usage.get("prompt", 0)
    entry["completion"] += token_usage.get("completion", 0)
    entry["calls"] += token_usage.get("calls", 0)
    request.token_usage["total_prompt"] += token_usage.get("prompt", 0)
    request.token_usage["total_completion"] += token_usage.get("completion", 0)
