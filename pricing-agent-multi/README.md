# IRS Pricing Agent — LangGraph Multi-Agent System

A derivatives pricing system built on LangGraph. Prices interest rate swaps (IRS), computes Greeks/sensitivities, fetches live market data via yfinance, and generates Excel + PDF reports.

---

## Architecture

```
parser → market_data → [interrupt] → confirmation → library_check → (builder loop) → pricer → reporter
```

Implemented as a LangGraph `StateGraph`. Every node is a plain Python function `(state: PricingState) -> dict`. State flows through the graph; nodes return only the keys they modify.

| Node | What it does | LLM? |
|------|-------------|------|
| `parser` | Reads Excel, classifies instruments, proposes models | No |
| `market_data` | Fetches par rates from yfinance (or hardcoded fallback) | No |
| `confirmation` | Human-in-the-loop pause — user approves proposed models | No |
| `library_check` | Checks which models exist in `pricing_lib/` | No |
| `builder` | Generates + sandbox-tests + reviews missing models | Yes — only for non-IRS |
| `pricer` | Bootstraps curve, prices each IRS, DV01, key rate durations, validates | No |
| `reporter` | Writes `results.xlsx` and `report.pdf` | No |

The LLM only runs inside the Builder node's `generate_model_package` call. For IRS-only workloads all nodes are pure Python.

---

## Prerequisites

Install Python dependencies from `pricing-agent-multi/`:

```bash
pip install -r requirements.txt
```

Configure an LLM (first match wins):

| Option | Env vars to set |
|--------|----------------|
| Azure OpenAI | `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY` |
| OpenAI | `OPENAI_API_KEY` |
| Ollama (local) | none — defaults to `qwen2.5-coder:7b` at `localhost:11434` |

The LLM is only needed for the Builder node. IRS-only runs work without any LLM configured.

---

## Running

From the `pricing-agent-multi/` directory:

```bash
# With hardcoded test curve (reproducible ground truth)
FORCE_FALLBACK_CURVE=1 python -m multi_agent.run tests/fixtures/sample_irs.xlsx

# With live yfinance rates
python -m multi_agent.run tests/fixtures/sample_irs.xlsx
```

The pipeline will:
1. Parse your file and display the proposed pricing models
2. Pause for confirmation — press Enter to approve
3. Fetch market data, price all IRS instruments, compute Greeks
4. Write `outputs/results.xlsx` and `outputs/report.pdf`

---

## Ground truth

These NPVs must match exactly when running with `FORCE_FALLBACK_CURVE=1`:

| Instrument | NPV | DV01 |
|-----------|-----|------|
| IRS-001: $10M, 3.5% fixed, 5Y, pay-fixed | +$179,356.48 | $4,435.92 |
| IRS-002: $5M, 4.0% fixed, 3Y, receive-fixed | −$13,944.66 | −$1,391.89 |

---

## Input file format

Two sheets required in `.xlsx`:

**`Instruments` sheet** — columns:
`id`, `type`, `notional`, `fixed_rate`, `tenor_years`, `fixed_frequency`, `floating_frequency`, `pay_fixed`

**`MarketData` sheet** — columns:
`tenor_years`, `par_rate`

See `tests/fixtures/sample_irs.xlsx` for an example (2 IRS instruments, 6-point curve).

---

## Market data

Live mode fetches Treasury yields from yfinance as swap rate proxies:

| Tenor | Ticker | Note |
|-------|--------|------|
| 1Y | `^IRX` | 13-week T-bill proxy |
| 2Y, 3Y, 5Y | `^FVX` | 5Y Treasury — same rate for all three tenors |
| 7Y, 10Y | `^TNX` | 10Y Treasury — same rate for both |

These are indicative only — the 2Y/3Y/5Y segment will be flat. Not suitable for production without a real swap rate feed. The PDF audit section logs every ticker fetched, the raw value, and the proxy note.

Set `FORCE_FALLBACK_CURVE=1` to skip yfinance and use hardcoded rates (useful for testing).

---

## Outputs

| File | Description |
|------|-------------|
| `outputs/results.xlsx` | Summary, Cashflows, and Curve sheets |
| `outputs/report.pdf` | Per-instrument tables, Greeks, validation status, and market data audit section |

---

## Repo layout

```
pricing-agent-multi/
├── multi_agent/
│   ├── graph.py              ← StateGraph definition + routing functions
│   ├── state.py              ← PricingState TypedDict + initial_state()
│   ├── llm.py                ← LLM client (Azure → OpenAI → Ollama)
│   ├── run.py                ← CLI entry point
│   ├── nodes/
│   │   ├── parser.py
│   │   ├── market_data.py
│   │   ├── confirmation.py
│   │   ├── library_check.py
│   │   ├── builder.py
│   │   ├── pricer.py
│   │   └── reporter.py
│   └── tools/
│       ├── parser_tools.py
│       ├── pricer_tools.py
│       ├── reporter_tools.py
│       └── builder_tools.py
├── pricing_lib/               ← Pure math library (DO NOT MODIFY)
├── io_handlers/               ← File I/O
├── tests/fixtures/
│   └── sample_irs.xlsx
├── outputs/
└── archive/
    └── pre_langgraph_migration/  ← old custom orchestration layer
```

---

## Design notes

**Deterministic nodes call tools directly.** Parser, pricer, and reporter have fixed execution orders — no LLM reasoning needed. `create_react_agent` is intentionally not used for these nodes; direct tool calls are simpler, faster, and work with any LLM backend.

**Module-level state.** `_pricer_state` and `_reporter_state` hold the live `Curve` object between tool calls within a node run (it can't be serialised into graph state). Both are reset at the start of each node.

**Checkpointing.** SQLite via `langgraph-checkpoint-sqlite`, keyed by `thread_id`. Pass `':memory:'` to `build_graph()` for in-process testing.

**Human-in-the-loop.** `interrupt_before=["confirmation"]` pauses execution before the confirmation node. The caller injects `confirmed_models` via `graph.update_state()` and resumes with `graph.stream(None, config)`.
