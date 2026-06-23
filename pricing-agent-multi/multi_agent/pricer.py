"""Pricer node — bootstraps curve, prices instruments, computes Greeks.

Calls tools directly in a fixed order per instrument: the IRS workflow is
fully deterministic (bootstrap → price → dv01 → krd → validate), so a
react agent adds no value.

Module-level _pricer_state holds the live Curve object between tool calls
(it cannot be serialised into an LLM message). Reset at the start of each
pricer_node run via reset_pricer_state().
"""

from __future__ import annotations

import datetime

from langchain_core.tools import tool

from pricing_lib.curves import Curve, bootstrap_yield_curve
from pricing_lib.greeks import compute_dv01, compute_key_rate_durations
from pricing_lib.pricers import price_irs as _price_irs
from pricing_lib.validation import validate_irs_result

from multi_agent.state import PricingState


# ── Module-level state (reset before each node run) ───────────────────────────

_pricer_state: dict = {}


def reset_pricer_state() -> None:
    """Clear per-run state. Call before each pricer_node execution."""
    _pricer_state.clear()


def get_pricer_state() -> dict:
    """Return accumulated pricing results, greeks, validation log, and curve."""
    return {
        "pricing_results": _pricer_state.get("pricing_results", {}),
        "greeks":          _pricer_state.get("greeks", {}),
        "validation_log":  _pricer_state.get("validation_log", {}),
        "curve":           _pricer_state.get("curve"),
    }


def _parse_tenor_key(key) -> float:
    """Convert tenor keys like '1Y', '1.0', or 1 to float years."""
    s = str(key).upper().strip()
    if s.endswith("Y"):
        s = s[:-1]
    return float(s)


# ── Tools ─────────────────────────────────────────────────────────────────────

@tool
def bootstrap_curve(par_rates: dict) -> dict:
    """Bootstrap a discount curve from par swap rates. Call this once before pricing.

    Args:
        par_rates: Dict mapping tenor to decimal par rate. Tenor keys may be
                   strings like '1Y', '2Y', '5Y' or numeric strings like '1', '5'.
                   Values are decimal rates, e.g. {'1Y': 0.045, '5Y': 0.039}.

    Returns a dict with 'status', 'tenors' (list of float years), and 'pillar_count'.
    On failure returns {'error': '<message>'}.
    """
    try:
        float_rates = {_parse_tenor_key(k): float(v) for k, v in par_rates.items()}
        curve = bootstrap_yield_curve(float_rates)
        _pricer_state["curve"] = curve
        return {
            "status": "ok",
            "tenors": curve.tenors,
            "pillar_count": len(curve.tenors),
        }
    except Exception as e:
        return {"error": f"bootstrap_curve failed: {e}"}


@tool
def price_irs_tool(instrument_id: str, instrument_data: dict) -> dict:
    """Price an IRS instrument using the bootstrapped curve. Call bootstrap_curve first.

    Args:
        instrument_id: Unique ID string for this instrument (e.g. 'IRS-001').
        instrument_data: Dict with keys: notional (float), fixed_rate (decimal float),
                         tenor_years (float), fixed_frequency (int, e.g. 2 for semi-annual),
                         floating_frequency (int, e.g. 4 for quarterly),
                         pay_fixed (bool, True = payer swap).

    Returns a dict with: status, instrument_id, npv, fixed_leg_pv, floating_leg_pv,
    par_rate. On failure returns {'error': '<message>'}.
    """
    curve: Curve | None = _pricer_state.get("curve")
    if curve is None:
        return {"error": "No curve available. Call bootstrap_curve first."}
    try:
        result = _price_irs(
            notional=float(instrument_data["notional"]),
            fixed_rate=float(instrument_data["fixed_rate"]),
            tenor_years=float(instrument_data["tenor_years"]),
            fixed_frequency=int(instrument_data["fixed_frequency"]),
            floating_frequency=int(instrument_data["floating_frequency"]),
            curve=curve,
            pay_fixed=bool(instrument_data.get("pay_fixed", True)),
        )
        _pricer_state.setdefault("pricing_results", {})[instrument_id] = result
        return {
            "status": "ok",
            "instrument_id": instrument_id,
            "npv": round(result["npv"], 2),
            "fixed_leg_pv": round(result["fixed_leg_pv"], 2),
            "floating_leg_pv": round(result["floating_leg_pv"], 2),
            "par_rate": round(result["par_rate"], 6),
        }
    except Exception as e:
        return {"error": f"price_irs failed for {instrument_id}: {e}"}


@tool
def compute_dv01_tool(instrument_id: str, instrument_data: dict) -> dict:
    """Compute DV01 (dollar value of 1bp parallel shift) for an IRS. Call after price_irs_tool.

    Args:
        instrument_id: Unique ID string for the instrument.
        instrument_data: Same instrument dict as price_irs_tool.

    Returns a dict with: status, instrument_id, dv01 (float, positive for pay-fixed).
    On failure returns {'error': '<message>'}.
    """
    curve: Curve | None = _pricer_state.get("curve")
    if curve is None:
        return {"error": "No curve available. Call bootstrap_curve first."}
    try:
        dv01 = compute_dv01(instrument_data, curve)
        _pricer_state.setdefault("greeks", {}).setdefault(instrument_id, {})["dv01"] = dv01
        return {"status": "ok", "instrument_id": instrument_id, "dv01": round(dv01, 2)}
    except Exception as e:
        return {"error": f"compute_dv01 failed for {instrument_id}: {e}"}


@tool
def compute_key_rate_durations_tool(instrument_id: str, instrument_data: dict) -> dict:
    """Compute key rate DV01s at each curve pillar. Call after compute_dv01_tool.

    Args:
        instrument_id: Unique ID string for the instrument.
        instrument_data: Same instrument dict as price_irs_tool.

    Returns a dict with: status, instrument_id, key_rate_durations
    (dict mapping tenor years as string to DV01 float).
    On failure returns {'error': '<message>'}.
    """
    curve: Curve | None = _pricer_state.get("curve")
    if curve is None:
        return {"error": "No curve available. Call bootstrap_curve first."}
    try:
        krd = compute_key_rate_durations(instrument_data, curve)
        _pricer_state.setdefault("greeks", {}).setdefault(instrument_id, {})["key_rate_durations"] = krd
        rounded = {str(k): round(v, 2) for k, v in krd.items()}
        return {"status": "ok", "instrument_id": instrument_id, "key_rate_durations": rounded}
    except Exception as e:
        return {"error": f"compute_key_rate_durations failed for {instrument_id}: {e}"}


@tool
def validate_result_tool(instrument_id: str, instrument_data: dict) -> dict:
    """Run sanity checks on a priced instrument. Call last, after Greeks are computed.

    Args:
        instrument_id: Unique ID string for the instrument.
        instrument_data: Same instrument dict as price_irs_tool.

    Returns a dict with: status, instrument_id, validation_status ('pass' or 'flagged'),
    and warnings (list of strings). On failure returns {'error': '<message>'}.
    """
    pricing_result = _pricer_state.get("pricing_results", {}).get(instrument_id)
    if pricing_result is None:
        return {"error": f"No pricing result for {instrument_id}. Call price_irs_tool first."}
    greeks = _pricer_state.get("greeks", {}).get(instrument_id, {})
    try:
        warnings = validate_irs_result(instrument_data, pricing_result, greeks)
        _pricer_state.setdefault("validation_log", {})[instrument_id] = warnings
        return {
            "status": "ok",
            "instrument_id": instrument_id,
            "validation_status": "pass" if not warnings else "flagged",
            "warnings": warnings,
        }
    except Exception as e:
        return {"error": f"validate_result failed for {instrument_id}: {e}"}


# ── Node ──────────────────────────────────────────────────────────────────────

def pricer_node(state: PricingState) -> dict:
    """Bootstrap curve, price all IRS instruments, compute Greeks and validate."""
    reset_pricer_state()

    par_rates = state["market_data"]["par_rates"]
    curve_result = bootstrap_curve.invoke({"par_rates": par_rates})
    if "error" in curve_result:
        return {
            "error": curve_result["error"],
            "handoff_log": state["handoff_log"] + [{
                "node": "pricer",
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "summary": f"Curve bootstrap failed: {curve_result['error']}",
            }],
        }

    irs_instruments = [
        i for i in state["instruments"]
        if i.get("type", "").upper() == "IRS"
    ]

    errors: list[str] = []
    for inst in irs_instruments:
        iid = inst["id"]

        r = price_irs_tool.invoke({"instrument_id": iid, "instrument_data": inst})
        if "error" in r:
            errors.append(r["error"])
            continue

        compute_dv01_tool.invoke({"instrument_id": iid, "instrument_data": inst})
        compute_key_rate_durations_tool.invoke({"instrument_id": iid, "instrument_data": inst})
        validate_result_tool.invoke({"instrument_id": iid, "instrument_data": inst})

    pricer_data = get_pricer_state()

    summary = f"Priced {len(pricer_data['pricing_results'])} instruments"
    if errors:
        summary += f"; {len(errors)} errors: {errors}"

    return {
        "pricing_results": pricer_data["pricing_results"],
        "greeks":          pricer_data["greeks"],
        "validation_log":  list(pricer_data["validation_log"].items()),
        "handoff_log": state["handoff_log"] + [{
            "node": "pricer",
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "summary": summary,
        }],
    }
