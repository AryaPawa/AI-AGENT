IRS Pricing Agent — Complete Codebase Description
What this is
A proof-of-concept AI agent that prices interest rate swaps (IRS) end-to-end. A user drops an Excel file containing swap definitions and market data; the agent reads it, prices each swap, computes risk sensitivities, validates results, and writes an Excel + PDF report. The LLM that powers the agent runs locally via Ollama — no data leaves the machine.

Repository layout

pricing-agent/
├── pricing_lib/          # Pure Python math library (no LLM involvement)
│   ├── curves.py         # Yield curve bootstrapping + Curve class
│   ├── pricers.py        # IRS NPV calculation
│   ├── greeks.py         # DV01 and key rate durations via bump-and-reprice
│   ├── validation.py     # Sanity checks on pricing results
│   └── conventions.py   # Day-count (ACT/360, ACT/365, 30/360) and compounding helpers
├── agent/                # LLM orchestration layer
│   ├── orchestrator.py   # Main agent while-loop
│   ├── tools.py          # Tool functions the LLM can call + JSON schema definitions
│   ├── prompts.py        # System prompt (~250 words)
│   └── ollama_client.py  # HTTP client for Ollama's /api/chat endpoint
├── io_handlers/          # File I/O (no math)
│   ├── excel_reader.py   # Parses the input .xlsx into Python dicts
│   ├── excel_writer.py   # Writes results to .xlsx (3 sheets: Summary, Cashflows, Curve)
│   └── pdf_report.py     # Generates a formatted PDF via ReportLab
├── tests/
│   └── fixtures/
│       ├── build_sample.py   # Generates sample_irs.xlsx programmatically
│       └── sample_irs.xlsx   # 2 IRS instruments, 6-point market data curve
└── examples/
    └── run_sample.py     # End-to-end demo entry point
The math library (pricing_lib/)
curves.py — Curve class + bootstrap_yield_curve()

Curve is a dataclass holding tenors (list of floats, years), discount_factors (parallel list), and par_rates (the original input).
discount_factor(t): log-linear interpolation between pillars; raises ValueError if t exceeds the curve range.
zero_rate(t): continuously compounded zero rate, derived as -log(DF(t)) / t.
shift(bps): returns a new curve with all par rates shifted by bps basis points, used for bump-and-reprice.
bootstrap_yield_curve(par_swap_rates: dict[float, float]) -> Curve: iterative bootstrapping using the par-swap relationship R * Σ(DF_i * τ_i) = 1 - DF_T. Uses 50 fixed-point iterations per tenor pillar. Semi-annual fixed leg assumed (standard USD IRS). Works inward from shortest to longest tenor.
pricers.py — price_irs()

Prices an IRS in the single-curve (OIS) framework:

Fixed leg PV = Σ (notional × fixed_rate × τ_i × DF(t_i)) over all fixed payment dates
Floating leg PV = notional × (1 − DF(T_n)) — the par bond identity (no explicit forward rates needed)
NPV = floating_leg_pv − fixed_leg_pv if pay_fixed=True, reversed otherwise
Par rate = (1 − DF(T_n)) / Σ(τ_i × DF(t_i))
Returns: {npv, fixed_leg_pv, floating_leg_pv, par_rate, cashflows} where cashflows is a list of {time, coupon_amount, pv} dicts.
greeks.py — compute_dv01() and compute_key_rate_durations()

Both use bump-and-reprice (1 basis point = 0.0001):

compute_dv01: shifts the full curve +1bp via curve.shift(1.0), reprices, returns NPV_bumped − NPV_base. Positive for pay-fixed (fixed payer benefits when rates rise).
compute_key_rate_durations: for each key tenor in [1, 2, 3, 5, 7, 10] years that exists in the curve's par_rates, bumps only that single pillar +1bp, re-bootstraps the whole curve, reprices. Returns a dict[float, float] mapping tenor to key rate DV01.
validation.py — validate_irs_result()

Five sanity checks, any failure appends a warning string (no exceptions raised):

|NPV| / notional < 1.0 — catch wildly wrong pricing
DV01 sign: positive for pay-fixed, negative for receive-fixed
DV01 magnitude in range [notional × tenor × 0.00005, notional × tenor × 0.0002]
Sum of key rate DV01s within 10% of total DV01
Par rate in (0%, 20%)
conventions.py

Standalone helpers (not currently called by the pricing chain, available for future use):

act_360(), act_365(), thirty_360() — date-based day-count fractions
year_fraction(start, end, convention) — dispatch by name string
compounding_factor(rate, time, frequency) — periodic compounding
discount_factor(rate, time, compounding) — supports continuous/annual/semi-annual/quarterly/monthly
The input file format
Two sheets in .xlsx:

Instruments sheet — columns:

id (str), type (str, always "IRS" for now), notional (float), fixed_rate (float, decimal e.g. 0.035), tenor_years (float), fixed_frequency (int, e.g. 2 for semi-annual), floating_frequency (int, e.g. 4 for quarterly), pay_fixed (bool)
MarketData sheet — columns:

tenor_years (float), par_rate (float, decimal)
The sample file (sample_irs.xlsx) has:

IRS-001: $10M notional, 3.5% fixed, 5Y, pay-fixed
IRS-002: $5M notional, 4.0% fixed, 3Y, receive-fixed
Market data: 6 points at 1Y=4.5%, 2Y=4.3%, 3Y=4.1%, 5Y=3.9%, 7Y=3.85%, 10Y=3.8%
The agent layer
ollama_client.py — OllamaClient

Simple requests-based HTTP client. chat(messages, tools) posts to POST /api/chat on the Ollama server (default: http://localhost:11434) with stream=False. Raises:

ConnectionError if Ollama is not running
ValueError if the model isn't pulled (HTTP 404)
RuntimeError for timeouts or bad JSON
orchestrator.py — run_agent()

A while-loop up to max_iterations=40:

Send conversation history + all tool schemas to Ollama
If the response has tool_calls: dispatch each, append results to history as role: "tool" messages, loop
If no tool_calls: the agent is done — return {final_message, history}
State is held in a module-level _STATE dict (reset at start of each run via _set_state({})). Tools read/write _STATE to share data: instruments, market_data, curve, results, greeks, warnings.

tools.py

Nine tools exposed to the LLM (with full JSON-schema definitions):

Tool name	What it does
parse_excel_file(path)	Reads .xlsx, stores instruments + market data in _STATE
bootstrap_curve(par_rates)	Builds Curve from a dict of tenor→rate, stores in _STATE
price_irs(instrument_id)	Looks up instrument from _STATE, prices it, stores result
compute_dv01(instrument_id)	Computes DV01, stores in _STATE["greeks"]
compute_key_rate_durations(instrument_id)	Computes KRDs, stores in _STATE["greeks"]
validate_result(instrument_id)	Runs validation checks, stores warnings in _STATE
write_excel_output(output_path)	Writes results.xlsx from all _STATE data
generate_pdf_report(output_path)	Writes report.pdf from all _STATE data
ask_user_confirmation(question)	Prints question to CLI, reads stdin, returns {confirmed, response}
All tools return a dict. On failure they return {"error": "..."} — they never raise exceptions to the orchestrator. The orchestrator logs warnings when an error key is present.

prompts.py

System prompt (~250 words) instructs the agent to follow a strict 7-step workflow:

parse_excel_file
ask_user_confirmation (confirm instrument IDs + model selection)
bootstrap_curve
For each instrument: price_irs → compute_dv01 → compute_key_rate_durations → validate_result
write_excel_output
generate_pdf_report
Report paths + summarise all warnings
Hard rules baked into the prompt: never compute numbers yourself, surface errors immediately, include all validation warnings in the final message, use instrument IDs exactly as returned by parse_excel_file.

The output files
Excel (results.xlsx) — 3 sheets:

Summary: one row per instrument — ID, type, notional, fixed rate, tenor, position, NPV, fixed leg PV, floating leg PV, par rate, DV01, validation status. Navy headers, alternating blue rows.
Cashflows: one row per fixed coupon payment — instrument ID, time, coupon amount, PV.
Curve: one row per pillar — tenor, par rate, discount factor, continuously compounded zero rate.
PDF (report.pdf) — A4, ReportLab-generated:

Title page: run timestamp, instrument count, model description
One section per instrument: inputs table, pricing results table, key rate durations table, validation status (green "All checks passed" or red bullet-pointed warnings)
Curve summary table at the end
Footer on every page: "Generated by IRS Pricing Agent Prototype" + page number
Model and runtime
Default model: qwen2.5-coder:7b (updated from 14b — the 7b is what's pulled locally)
Ollama must be running locally (ollama serve)
The agent needs one yes confirmation from the user at the CLI (instrument IDs + model selection) before pricing begins
Entry point: python examples/run_sample.py from inside pricing-agent/
What is deliberately not built yet
Real-time market data feeds
Async / pause-resume (full spec mentions this for production)
Other instrument types (equity options, FX, credit)
Database persistence
Web UI
User authentication
Library auto-generation (the CLAUDE.md calls this "Mode 1")