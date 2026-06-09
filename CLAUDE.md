# CLAUDE.md

## Project: Derivatives Pricing Agent — LangGraph Multi-Agent System

A multi-agent derivatives pricing system built on LangGraph. Prices interest rate swaps (IRS), computes Greeks/sensitivities, fetches live market data via yfinance, and generates Excel + PDF reports. The active codebase lives entirely in `pricing-agent-multi/`.

The single-agent prototype (`pricing-agent/`) has been dropped. Do not reference it.

---

## Active project root

```
pricing-agent-multi/
```

All commands are run from inside this directory.

```bash
cd pricing-agent-multi
FORCE_FALLBACK_CURVE=1 python -m multi_agent.run tests/fixtures/sample_irs.xlsx  # test with fixed curve
python -m multi_agent.run tests/fixtures/sample_irs.xlsx                          # live yfinance rates
```

---

## Architecture: LangGraph StateGraph

```
parser → market_data → [interrupt] → confirmation → library_check → (builder loop) → pricer → reporter
```

The graph is defined in `multi_agent/graph.py`. Every node is a plain Python function `(state: PricingState) -> dict`. Routing between nodes is via `add_conditional_edges`.

### Node responsibilities

| Node | What it does | LLM? |
|------|-------------|------|
| `parser` | Reads Excel file, classifies instruments, proposes models | No — calls tools directly |
| `market_data` | Fetches par rates from yfinance (fallback to hardcoded if unavailable) | No |
| `confirmation` | Records user approval of proposed models in handoff log | No — logs only |
| `library_check` | Checks `pricing_lib/` and `registry.json` for required models | No |
| `builder` | Generates, sandbox-tests, and gets human review for a missing model | Yes — only fires for non-IRS instruments |
| `pricer` | Bootstraps curve, prices each IRS, computes DV01 + key rate durations, validates | No — calls tools directly |
| `reporter` | Writes `results.xlsx` and `report.pdf` | No — calls tools directly |

The LLM (`multi_agent/llm.py`) is only invoked inside the Builder node's `generate_model_package` tool call. All other nodes call their tools directly — the workflows are deterministic and need no reasoning.

### Human-in-the-loop

The graph uses `interrupt_before=["confirmation"]`. On first `graph.stream()` call, execution pauses before the confirmation node. After the user confirms, the caller injects `confirmed_models` via `graph.update_state()` and resumes with `graph.stream(None, config)`.

---

## Repo layout

```
pricing-agent-multi/
├── multi_agent/
│   ├── graph.py              ← StateGraph definition + routing functions
│   ├── state.py              ← PricingState TypedDict + initial_state()
│   ├── llm.py                ← LLM client (Azure → OpenAI → Ollama priority)
│   ├── run.py                ← CLI entry point: python -m multi_agent.run <file>
│   ├── nodes/
│   │   ├── parser.py
│   │   ├── market_data.py
│   │   ├── confirmation.py
│   │   ├── library_check.py
│   │   ├── builder.py
│   │   ├── pricer.py
│   │   └── reporter.py
│   └── tools/
│       ├── parser_tools.py    ← parse_excel_file, identify_instruments
│       ├── pricer_tools.py    ← bootstrap_curve, price_irs_tool, compute_dv01_tool, etc.
│       ├── reporter_tools.py  ← write_excel_output, generate_pdf_report
│       └── builder_tools.py   ← generate_model_package, run_sandbox_test, etc.
├── pricing_lib/               ← Pure math library (DO NOT MODIFY)
│   ├── curves.py              ← Curve class, bootstrap_yield_curve()
│   ├── pricers.py             ← price_irs()
│   ├── greeks.py              ← compute_dv01(), compute_key_rate_durations()
│   ├── validation.py          ← validate_irs_result()
│   └── conventions.py         ← day-count helpers
├── io_handlers/               ← File I/O (DO NOT MODIFY except pdf_report.py audit section)
│   ├── excel_reader.py
│   ├── excel_writer.py
│   └── pdf_report.py          ← generates PDF including yfinance audit section
├── tests/
│   └── fixtures/
│       └── sample_irs.xlsx    ← 2 IRS instruments, 6-point curve
├── outputs/                   ← generated reports land here
│   ├── results.xlsx
│   └── report.pdf
└── archive/
    └── pre_langgraph_migration/  ← old custom orchestration layer (reference only)
```

---

## State

`PricingState` is a LangGraph `TypedDict` defined in `multi_agent/state.py`. Key fields:

```python
file_path, excel_output_path, pdf_output_path   # inputs
instruments: list                                 # from parser
market_data: dict                                 # from market_data node
  # market_data["par_rates"]        → {tenor: rate}
  # market_data["yfinance_audit_log"] → list of fetch records
proposed_models: dict                             # {instrument_id: model_name}
confirmed_models: dict                            # set after user confirmation
missing_models: list                              # models not in library
pricing_results: dict                             # {instrument_id: {npv, ...}}
greeks: dict                                      # {instrument_id: {dv01, krd}}
validation_log: list                              # [(instrument_id, [warnings])]
reports_written: list                             # output file paths
handoff_log: list                                 # [{node, timestamp, summary}]
```

---

## Ground truth (FORCE_FALLBACK_CURVE=1)

These NPVs must match exactly when running with the hardcoded fallback curve:

| Instrument | NPV | DV01 |
|-----------|-----|------|
| IRS-001: $10M, 3.5% fixed, 5Y, pay-fixed | +$179,356.48 | $4,435.92 |
| IRS-002: $5M, 4.0% fixed, 3Y, receive-fixed | −$13,944.66 | −$1,391.89 |

If these numbers change, the math library has been broken.

---

## LLM configuration (`multi_agent/llm.py`)

Priority order (first configured wins):

1. **Azure OpenAI** — set `AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`, optionally `AZURE_OPENAI_DEPLOYMENT` (default `gpt-4o`)
2. **OpenAI** — set `OPENAI_API_KEY`, optionally `OPENAI_MODEL` (default `gpt-4o`)
3. **Ollama** — no env vars needed; defaults to `qwen2.5-coder:7b` at `localhost:11434`. Override with `OLLAMA_MODEL` or `OLLAMA_BASE_URL`

Note: the LLM only runs in the Builder node (`generate_model_package`). For IRS-only workloads all nodes execute as pure Python.

---

## Market data (`multi_agent/nodes/market_data.py`)

Live mode (default): fetches from yfinance using Treasury yield proxies.
Fallback mode: set `FORCE_FALLBACK_CURVE=1` to bypass yfinance entirely.

The tickers are proxies — 2Y/3Y/5Y all map to `^FVX` (5Y Treasury) and 7Y/10Y both map to `^TNX` (10Y Treasury). The curve will be flat in those segments. The PDF audit section shows every ticker fetched, the raw value, and the proxy note. This is intentionally labelled "indicative only" — not suitable for production without a real swap rate feed.

---

## Math library (`pricing_lib/`) — DO NOT MODIFY

- `curves.py` — log-linear interpolation, iterative par-swap bootstrapping (50 fixed-point iterations per pillar, semi-annual fixed leg assumed)
- `pricers.py` — single-curve OIS framework: floating leg = par bond identity, fixed leg = coupon PV sum
- `greeks.py` — bump-and-reprice: DV01 = full curve +1bp; key rate durations = individual pillar bumps + re-bootstrap
- `validation.py` — 5 sanity checks: NPV/notional bound, DV01 sign, DV01 magnitude range, KRD sum within 10% of DV01, par rate in (0%, 20%)

---

## Code style

- Type hints on every function signature
- Docstrings on every `@tool` function (the docstring is what the LLM sees when deciding which tool to call — keep it precise)
- No silent failures — nodes return `{"error": "..."}` and never raise into the graph
- `pricing_lib/` functions are pure — no side effects, no state
- Tools use module-level `_pricer_state` / `_reporter_state` for cross-call data that can't be serialised into LLM messages — reset before each node run

---

## Checkpointing

SQLite-backed via `langgraph-checkpoint-sqlite`. The `SqliteSaver` is instantiated directly (not as context manager — newer LangGraph API). Job state is keyed by `thread_id` (UUID). In-process tests pass `':memory:'` to `build_graph()`.

---

## What is IN scope

- Full pipeline: parser → market_data → confirmation → library_check → pricer → reporter
- Live yfinance market data with per-tenor audit log in PDF
- Human-in-the-loop confirmation via LangGraph interrupt/resume
- SQLite checkpointing for job persistence
- Builder agent (functional for non-IRS types; IRS uses pre-built models)
- Excel + PDF output with market data audit section

## What is OUT of scope

- Web UI
- Async/concurrent job execution (single-process only for now)
- Real USD swap rate feed (yfinance proxies only)
- Auth / multi-user

---

## gstack

gstack is installed at `~/.claude/skills/gstack`.

**Web browsing:** Always use the `/browse` skill for all web browsing. Never use `mcp__claude-in-chrome__*` tools.

Available skills:
`/office-hours`, `/plan-ceo-review`, `/plan-eng-review`, `/plan-design-review`, `/design-consultation`, `/design-shotgun`, `/design-html`, `/review`, `/ship`, `/land-and-deploy`, `/canary`, `/benchmark`, `/browse`, `/connect-chrome`, `/qa`, `/qa-only`, `/design-review`, `/setup-browser-cookies`, `/setup-deploy`, `/setup-gbrain`, `/retro`, `/investigate`, `/document-release`, `/document-generate`, `/codex`, `/cso`, `/autoplan`, `/plan-devex-review`, `/devex-review`, `/careful`, `/freeze`, `/guard`, `/unfreeze`, `/gstack-upgrade`, `/learn`
