"""Single place to configure the LLM. All nodes import from here."""

from __future__ import annotations

import os

from langchain_openai import AzureChatOpenAI, ChatOpenAI


def get_llm(temperature: float = 0.0):
    """Return the configured LLM instance.

    Priority:
    1. Azure OpenAI (if AZURE_OPENAI_ENDPOINT is set) — for EY production use
    2. OpenAI API (if OPENAI_API_KEY is set) — for development
    3. Ollama local (if OLLAMA_BASE_URL or no other config) — for offline use
       Model defaults to qwen2.5-coder:7b (set OLLAMA_MODEL to override).
    """
    azure_endpoint = os.getenv("AZURE_OPENAI_ENDPOINT")
    if azure_endpoint:
        return AzureChatOpenAI(
            azure_endpoint=azure_endpoint,
            azure_deployment=os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o"),
            api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-02-01"),
            api_key=os.getenv("AZURE_OPENAI_API_KEY"),
            temperature=temperature,
        )

    openai_key = os.getenv("OPENAI_API_KEY")
    if openai_key:
        return ChatOpenAI(
            model=os.getenv("OPENAI_MODEL", "gpt-4o"),
            temperature=temperature,
            api_key=openai_key,
        )

    # Fall through to Ollama for local / offline use
    from langchain_ollama import ChatOllama

    return ChatOllama(
        model=os.getenv("OLLAMA_MODEL", "qwen2.5-coder:7b"),
        base_url=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
        temperature=temperature,
    )
