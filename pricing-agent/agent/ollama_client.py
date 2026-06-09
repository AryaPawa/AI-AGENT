"""Minimal HTTP client for Ollama's /api/chat endpoint with tool calling."""

from __future__ import annotations

import json
import requests


class OllamaClient:
    def __init__(
        self,
        model: str = "qwen2.5-coder:14b",
        host: str = "http://localhost:11434",
        timeout: int = 300,
    ):
        self.model = model
        self.host = host.rstrip("/")
        self.timeout = timeout

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        """Send a chat completion request to Ollama.

        Args:
            messages: Conversation history in OpenAI-compatible format.
            tools: List of tool definitions in Ollama's JSON schema format.

        Returns:
            Ollama's response dict (message, done, etc.).

        Raises:
            ConnectionError: If Ollama is not running.
            ValueError: If the model is not pulled or tool calling is unsupported.
            RuntimeError: For other HTTP or JSON errors.
        """
        payload: dict = {
            "model": self.model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools

        try:
            resp = requests.post(
                f"{self.host}/api/chat",
                json=payload,
                timeout=self.timeout,
            )
        except requests.exceptions.ConnectionError:
            raise ConnectionError(
                f"Cannot connect to Ollama at {self.host}. "
                "Start it with: ollama serve"
            )
        except requests.exceptions.Timeout:
            raise RuntimeError(
                f"Request to Ollama timed out after {self.timeout}s. "
                "The model may be loading — try again in a moment."
            )

        if resp.status_code == 404:
            raise ValueError(
                f"Model '{self.model}' not found in Ollama. "
                f"Pull it with: ollama pull {self.model}"
            )

        if resp.status_code != 200:
            raise RuntimeError(
                f"Ollama returned HTTP {resp.status_code}: {resp.text[:500]}"
            )

        try:
            data = resp.json()
        except json.JSONDecodeError as e:
            raise RuntimeError(f"Ollama returned invalid JSON: {e}")

        return data

    def list_models(self) -> list[str]:
        """Return names of models available in this Ollama instance."""
        try:
            resp = requests.get(f"{self.host}/api/tags", timeout=10)
        except requests.exceptions.ConnectionError:
            raise ConnectionError(
                f"Cannot connect to Ollama at {self.host}. "
                "Start it with: ollama serve"
            )
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]
