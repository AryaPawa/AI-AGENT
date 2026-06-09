"""Market data node — fetches live curve rates via yfinance (no LLM)."""

from __future__ import annotations

import datetime
import os

import yfinance as yf

from multi_agent.state import PricingState

SWAP_RATE_TICKERS: dict[str, tuple[str, str]] = {
    "1Y":  ("^IRX",  "13-week T-bill proxy"),
    "2Y":  ("^FVX",  "5-year Treasury as 2Y proxy"),
    "3Y":  ("^FVX",  "5-year Treasury as 3Y proxy"),
    "5Y":  ("^FVX",  "5-year Treasury"),
    "7Y":  ("^TNX",  "10-year Treasury as 7Y proxy"),
    "10Y": ("^TNX",  "10-year Treasury"),
}

FALLBACK_CURVE: dict[str, float] = {
    "1Y": 0.045, "2Y": 0.043, "3Y": 0.041,
    "5Y": 0.039, "7Y": 0.0385, "10Y": 0.038,
}


def market_data_node(state: PricingState) -> dict:
    if os.getenv("FORCE_FALLBACK_CURVE") == "1":
        return _use_fallback(state, reason="FORCE_FALLBACK_CURVE env var set")

    audit_log: list[dict] = []
    par_rates: dict[str, float] = {}

    for tenor, (ticker, proxy_note) in SWAP_RATE_TICKERS.items():
        try:
            hist = yf.Ticker(ticker).history(period="1d")
            if hist.empty:
                raise ValueError(f"Empty response for {ticker}")
            raw = float(hist["Close"].iloc[-1])
            rate = raw / 100.0
            par_rates[tenor] = rate
            audit_log.append({
                "ticker": ticker,
                "tenor": tenor,
                "raw_value": raw,
                "converted_value": rate,
                "fetch_timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                "source": "yfinance",
                "proxy_note": proxy_note,
            })
        except Exception as e:
            par_rates[tenor] = FALLBACK_CURVE[tenor]
            audit_log.append({
                "ticker": ticker,
                "tenor": tenor,
                "raw_value": None,
                "converted_value": FALLBACK_CURVE[tenor],
                "fetch_timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                "source": "fallback",
                "proxy_note": f"yfinance failed ({e}). Used hardcoded fallback.",
            })

    # Fetch equity/FX spots for any non-IRS instruments
    for inst in state.get("instruments", []):
        ticker = inst.get("ticker")
        if ticker and inst.get("type") in ("EQUITY_OPTION", "FX_FORWARD"):
            try:
                hist = yf.Ticker(ticker).history(period="1d")
                spot = float(hist["Close"].iloc[-1]) if not hist.empty else None
                audit_log.append({
                    "ticker": ticker,
                    "instrument_id": inst["id"],
                    "raw_value": spot,
                    "converted_value": spot,
                    "fetch_timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                    "source": "yfinance",
                    "proxy_note": f"Spot price for {inst['type']}",
                })
            except Exception as e:
                audit_log.append({
                    "ticker": ticker,
                    "instrument_id": inst["id"],
                    "raw_value": None,
                    "converted_value": None,
                    "fetch_timestamp": datetime.datetime.utcnow().isoformat() + "Z",
                    "source": "error",
                    "proxy_note": str(e),
                })

    return {
        "market_data": {
            "curve_date": datetime.date.today().isoformat(),
            "par_rates": par_rates,
            "yfinance_audit_log": audit_log,
        },
        "handoff_log": state["handoff_log"] + [{
            "node": "market_data",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "summary": f"Fetched {len(par_rates)} rate tenors via yfinance",
        }],
    }


def _use_fallback(state: PricingState, reason: str) -> dict:
    return {
        "market_data": {
            "curve_date": datetime.date.today().isoformat(),
            "par_rates": FALLBACK_CURVE,
            "yfinance_audit_log": [{
                "source": "fallback",
                "proxy_note": reason,
                "tenors": list(FALLBACK_CURVE.keys()),
                "fetch_timestamp": datetime.datetime.utcnow().isoformat() + "Z",
            }],
        },
        "handoff_log": state["handoff_log"] + [{
            "node": "market_data",
            "timestamp": datetime.datetime.utcnow().isoformat(),
            "summary": f"Used fallback curve ({reason})",
        }],
    }
