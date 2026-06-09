# IRS Pricing Agent

A proof-of-concept AI agent that prices interest rate swaps (IRS) and computes
Greeks. Drop an Excel file describing your instruments and market data at the CLI,
and the agent prices everything, validates the results, and writes an Excel + PDF report.

The agent is powered by a local LLM via [Ollama](https://ollama.com) — no data leaves
the machine.

---

## Setup

### 1. Install Ollama and pull the model

See [ollama_setup.md](ollama_setup.md) for full instructions.

```bash
brew install ollama          # macOS; see ollama_setup.md for Linux/Windows
ollama serve                 # keep running in a separate terminal
ollama pull qwen2.5-coder:14b
```

### 2. Install Python dependencies

Requires Python 3.11+.

```bash
cd pricing-agent
python -m venv .venv
source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

---

## Run the demo

```bash
cd pricing-agent
source .venv/bin/activate
python examples/run_sample.py
```

This:
1. Generates `tests/fixtures/sample_irs.xlsx` (two swaps: a 5Y $10M pay-fixed and a 3Y $5M receive-fixed).
2. Starts the agent. The agent will ask you to confirm the instruments and model before pricing.
3. Writes results to `outputs/results.xlsx` and `outputs/report.pdf`.

Expected runtime: 30 seconds to 2 minutes (most of which is LLM token generation).

---

## Input file format

The input `.xlsx` must have two sheets:

**Instruments** — one row per swap:

| id | type | notional | fixed_rate | tenor_years | fixed_frequency | floating_frequency | pay_fixed |
|----|------|----------|------------|-------------|-----------------|-------------------|-----------|
| IRS-001 | IRS | 10000000 | 0.035 | 5 | 2 | 4 | TRUE |

**MarketData** — par swap rates:

| tenor_years | par_rate |
|-------------|----------|
| 1 | 0.045 |
| 5 | 0.039 |

---

## Output

- **Excel** (`outputs/results.xlsx`): three sheets — Summary (NPV, DV01, par rate, validation status per instrument), Cashflows (all fixed leg cashflows), Curve (bootstrapped discount factors and zero rates).
- **PDF** (`outputs/report.pdf`): title page, one section per instrument (inputs, NPV, Greek breakdown, validation warnings), curve summary.

---

## Run tests

```bash
pytest tests/ -v
```

All 77 tests run in under 1 second (no LLM required).

---

## Architecture

```
User uploads .xlsx
    ↓
Agent parses → identifies IRS instruments
    ↓
Agent confirms model selection with user (CLI prompt)
    ↓
Agent calls library: bootstrap_curve() → price_irs() → compute_greeks()
    ↓
Agent validates outputs (bounds check, internal consistency)
    ↓
Agent generates Excel + PDF report
```

Key files:

| File | Purpose |
|------|---------|
| `pricing_lib/curves.py` | Yield curve bootstrapping |
| `pricing_lib/pricers.py` | IRS pricing (DCF, single-curve) |
| `pricing_lib/greeks.py` | DV01 and key rate durations |
| `pricing_lib/validation.py` | Sanity checks |
| `agent/orchestrator.py` | Main agent loop |
| `agent/tools.py` | Tool definitions exposed to the LLM |
| `agent/prompts.py` | System prompt |

---

## Known limitations

- **Single-curve only.** The prototype uses the same curve for discounting and floating rate projection (OIS-style). A multi-curve setup (e.g. SOFR discounting, LIBOR projection) is not implemented.
- **Simple payment schedule.** Payment dates are computed as evenly-spaced fractions of a year, not from a business-day calendar. Production use requires a proper date-rolling library.
- **No async pause/resume.** The user must be present at the CLI for the full run.
- **IRS only.** Equity options, FX, and credit instruments are out of scope for this prototype.
- **Ollama required.** The agent needs a locally running Ollama instance with the model pulled.
