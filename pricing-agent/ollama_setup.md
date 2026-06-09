# Ollama Setup

## 1. Install Ollama

### macOS
```bash
brew install ollama
```
Or download the installer from https://ollama.com/download.

### Linux
```bash
curl -fsSL https://ollama.com/install.sh | sh
```

### Windows
Download the installer from https://ollama.com/download.

## 2. Start the Ollama server

```bash
ollama serve
```

This starts the HTTP API on `http://localhost:11434`. Keep this terminal open while running the agent.

## 3. Pull the model

```bash
ollama pull qwen2.5-coder:7b
```

This downloads ~9GB. Required RAM: 16GB+. The download is cached; subsequent runs are instant.

## 4. Verify

```bash
ollama list
```

You should see `qwen2.5-coder:14b` in the output.

## Alternative models

If you have less RAM or want faster responses, you can swap the model in `agent/ollama_client.py`:

| Model | RAM needed | Notes |
|-------|-----------|-------|
| `qwen2.5-coder:14b` | 16GB | Default, best tool-calling quality |
| `qwen2.5-coder:7b` | 8GB | Faster, slightly lower quality |
| `llama3.1:8b` | 8GB | Good general reasoning |
| `qwen2.5:32b` | 32GB | Higher quality if you have the RAM |
