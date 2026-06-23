# IRS Pricing Agent

A multi-agent derivatives pricing system built on LangGraph. Upload an Excel file with instrument definitions and market data — the system prices each IRS, computes Greeks, and writes Excel + PDF reports.

---

## How it works

The pipeline is a LangGraph `StateGraph`. Nodes run in order; each one returns only the state keys it modifies.

```
parser → [interrupt] → confirmation → library_check → (builder loop) → pricer → reporter
```

| Node | What it does | Uses LLM? |
|------|-------------|-----------|
| `parser` | Reads the uploaded Excel file. Extracts instruments and market data (par rates). Proposes a pricing model for each instrument. | No |
| `confirmation` | Pauses for human approval of proposed models. Execution resumes after the user confirms. | No |
| `library_check` | Checks which proposed models exist in `pricing_lib/`. Queues missing ones for the builder. | No |
| `builder` | For each missing model: generates Python code via LLM, runs sandbox tests, waits for human review, saves to `pricing_lib/generated/`. Loops until all models are built. | Yes — only for non-IRS instruments |
| `pricer` | Bootstraps the discount curve. Prices each IRS, computes DV01 and key rate durations, validates results. | No |
| `reporter` | Writes `outputs/results.xlsx`, `outputs/report.pdf`, and `outputs/ipv_validation_report.docx`. | No |

The LLM is only used by the builder node. For IRS-only workloads (the default), the entire pipeline runs as pure Python.

---

## Setup

### 1. Install dependencies

From the `pricing-agent-multi/` directory:

```bash
pip install -r requirements.txt
```

### 2. Set up Ollama (local LLM — only needed for non-IRS instruments)

Ollama runs a model locally. The builder uses it to generate pricing code for instrument types not already in `pricing_lib/`.

**Install Ollama:**
```bash
# macOS
brew install ollama

# Linux
curl -fsSL https://ollama.com/install.sh | sh
```

**Pull the default model:**
```bash
ollama pull qwen2.5-coder:7b
```

**Start the server:**
```bash
ollama serve
```

Ollama runs at `http://localhost:11434` by default. Override with env vars:

```bash
OLLAMA_MODEL=codellama:13b          # use a different model
OLLAMA_BASE_URL=http://my-host:11434  # use a remote server
```

### 3. LLM priority (first configured wins)

| Option | Env vars |
|--------|----------|
| Azure OpenAI | `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| Ollama (local) | none — auto-detected at `localhost:11434` |

Copy `.env.example` to `.env` and fill in what you have. If you're only pricing IRS instruments, you can skip LLM setup entirely.

---

## Running

```bash
# From pricing-agent-multi/
python -m multi_agent.run tests/fixtures/sample_irs.xlsx
```

The pipeline will:
1. Parse the file and print the proposed pricing models
2. Pause and ask for confirmation — press Enter to approve
3. Price all IRS instruments and compute Greeks
4. Write reports to `outputs/`

---

## Input file format

The input must be an `.xlsx` file with two sheets.

**`Instruments` sheet** — one row per instrument:

| Column | Type | Example |
|--------|------|---------|
| `id` | string | `IRS-001` |
| `type` | string | `IRS` |
| `notional` | float | `10000000` |
| `fixed_rate` | decimal | `0.035` |
| `tenor_years` | float | `5.0` |
| `fixed_frequency` | int (payments/year) | `2` |
| `floating_frequency` | int (payments/year) | `4` |
| `pay_fixed` | bool | `TRUE` |

**`MarketData` sheet** — one row per curve pillar:

| Column | Type | Example |
|--------|------|---------|
| `tenor_years` | float | `5.0` |
| `par_rate` | decimal | `0.039` |

See `tests/fixtures/sample_irs.xlsx` for a working example (2 instruments, 6-point curve).

---

## Ground truth

When running with `tests/fixtures/sample_irs.xlsx`, you should get:

| Instrument | NPV | DV01 |
|-----------|-----|------|
| IRS-001: $10M, 3.5% fixed, 5Y, pay-fixed | +$179,356.48 | $4,435.92 |
| IRS-002: $5M, 4.0% fixed, 3Y, receive-fixed | −$13,944.66 | −$1,391.89 |

If these numbers change, something in `pricing_lib/` has been broken.

---

## File map

```
pricing-agent-multi/
├── multi_agent/
│   ├── run.py          ← CLI entry point. Start here.
│   ├── graph.py        ← Pipeline wiring — nodes, edges, routing functions.
│   ├── state.py        ← PricingState TypedDict. Defines every field in shared state.
│   ├── llm.py          ← LLM client. Returns whichever backend is configured.
│   ├── prompts.py      ← System prompts for all agents, in one place.
│   ├── parser.py       ← Parser node + tools. Reads the uploaded file.
│   ├── pipeline.py     ← Confirmation and library_check nodes.
│   ├── pricer.py       ← Pricer node + tools. Curve bootstrap, pricing, Greeks.
│   ├── reporter.py     ← Reporter node + tools. Writes all output files.
│   └── builder.py      ← Builder node + tools. LLM code generation for new models.
│
├── pricing_lib/        ← Pure math. Do not modify.
│   ├── curves.py       ← Curve class, bootstrap_yield_curve()
│   ├── pricers.py      ← price_irs()
│   ├── greeks.py       ← compute_dv01(), compute_key_rate_durations()
│   ├── validation.py   ← validate_irs_result() — 5 sanity checks
│   └── conventions.py  ← Day-count helpers
│
├── io_handlers/        ← File I/O. Modify pdf_report.py to change report layout.
│   ├── excel_reader.py ← Reads the input .xlsx file
│   ├── excel_writer.py ← Writes results.xlsx
│   ├── pdf_report.py   ← Generates report.pdf
│   └── ipv_report.py   ← Generates ipv_validation_report.docx
│
├── tests/fixtures/
│   └── sample_irs.xlsx ← Test input file
└── outputs/            ← Generated reports land here
```

**When working on a node:** open its file (e.g. `pricer.py`). The node function, tools, and any module-level state are all in that one file.

**When changing report layout:** edit `io_handlers/pdf_report.py` or `io_handlers/excel_writer.py`.

**When changing what gets passed between nodes:** edit `multi_agent/state.py`.

---

## Coding conventions

**Each pipeline stage is one file.** Node function, tools, and module-level state live together. You should not need to jump between files to understand what a node does.

**Nodes call tools directly.** Parser, pricer, and reporter have fixed execution orders, so there is no LLM react loop. The node function calls its tools in sequence and returns the result. Only the builder uses an LLM.

**Nodes return only what they change.** A node returns a dict with the state keys it modified. LangGraph merges this into the shared state — you do not return the full state.

**No silent failures.** Nodes return `{"error": "..."}` on failure. They do not raise into the graph. The routing functions in `graph.py` check for the `error` key and route to `END` if set.

**Module-level state for large objects.** `_pricer_state` in `pricer.py` and `_reporter_state` in `reporter.py` hold the live `Curve` object between tool calls within a node run (it cannot be serialised into LangGraph state). Both are reset at the start of each node run — see `reset_pricer_state()` and `set_reporter_state()`.

**`pricing_lib/` is read-only.** The math library is pure Python with no side effects. Do not modify it. If you think you need to change it, discuss first.

**Type hints on every function.** All function signatures should have type hints. Use `dict` with inline comments for shape (e.g. `# {id, type, notional, ...}`) rather than TypedDict for internal tool return values.

**Tool docstrings are load-bearing.** The docstring on each `@tool` function is what the LLM reads when deciding which tool to call. Keep them precise: describe inputs, outputs, and call order.

---

## Checkpointing

Jobs are checkpointed to `pricing_jobs.db` (SQLite) keyed by `thread_id`. Pass `':memory:'` to `build_graph()` for in-process testing without writing to disk:

```python
from multi_agent.graph import build_graph
graph = build_graph(db_path=":memory:")
```

---

## Builder — how new models get added

When a non-IRS instrument appears in the input file and no matching model exists in `pricing_lib/`:

1. `library_check_node` detects it as missing and adds it to `state["missing_models"]`
2. `builder_node` picks the first missing model and asks the LLM to generate Python code + unit tests + a math summary
3. The code is run through `pytest` in a sandboxed subprocess (3 attempts max)
4. If tests pass, a human review is requested via HTTP on port 8765 (or file drop in `review_queue/`)
5. On approval, the code is saved to `pricing_lib/generated/{model_name}.py` and the registry is updated
6. The graph loops back to `library_check` — this repeats until all missing models are built

IRS instruments always skip this loop because `single_curve_irs` ships in `pricing_lib/`.
