"""Validation checks for IRS pricing results."""

from __future__ import annotations


def validate_irs_result(
    instrument: dict,
    result: dict,
    greeks: dict,
) -> list[str]:
    """Run sanity checks on an IRS pricing result and return any warnings.

    Args:
        instrument: Instrument definition dict (notional, fixed_rate, tenor_years,
                    fixed_frequency, floating_frequency, pay_fixed).
        result: Output of price_irs() (npv, fixed_leg_pv, floating_leg_pv, par_rate).
        greeks: Dict with keys 'dv01' (float) and 'key_rate_durations' (dict).

    Returns:
        List of warning strings. Empty list means all checks passed cleanly.
    """
    warnings: list[str] = []

    notional = instrument.get("notional", 0.0)
    tenor = instrument.get("tenor_years", 0.0)
    pay_fixed = instrument.get("pay_fixed", True)
    npv = result.get("npv", 0.0)
    par_rate = result.get("par_rate", 0.0)
    dv01 = greeks.get("dv01", 0.0)
    krd = greeks.get("key_rate_durations", {})

    # 1. NPV magnitude sanity: |NPV| / notional < 1.0
    if notional > 0 and abs(npv) / notional >= 1.0:
        warnings.append(
            f"NPV magnitude ({npv:,.2f}) >= notional ({notional:,.2f}). "
            "This almost certainly indicates a calculation error."
        )

    # 2. DV01 sign check
    if pay_fixed and dv01 < 0:
        warnings.append(
            f"DV01 ({dv01:.2f}) is negative for a pay-fixed swap. "
            "Expected positive DV01 (fixed payer gains when rates rise)."
        )
    if not pay_fixed and dv01 > 0:
        warnings.append(
            f"DV01 ({dv01:.2f}) is positive for a receive-fixed swap. "
            "Expected negative DV01 (fixed receiver loses when rates rise)."
        )

    # 3. DV01 magnitude sanity: expected ≈ notional * tenor * 0.0001
    if notional > 0 and tenor > 0:
        lo = notional * tenor * 0.00005
        hi = notional * tenor * 0.0002
        if abs(dv01) < lo:
            warnings.append(
                f"|DV01| ({abs(dv01):.2f}) is below the lower sanity bound "
                f"({lo:.2f} = notional × tenor × 0.00005). Check the curve or inputs."
            )
        if abs(dv01) > hi:
            warnings.append(
                f"|DV01| ({abs(dv01):.2f}) exceeds the upper sanity bound "
                f"({hi:.2f} = notional × tenor × 0.0002). Check the curve or inputs."
            )

    # 4. Sum of key rate DV01s should be within 10% of total DV01
    if krd and abs(dv01) > 0:
        krd_sum = sum(krd.values())
        rel_diff = abs(krd_sum - dv01) / abs(dv01)
        if rel_diff > 0.10:
            warnings.append(
                f"Sum of key rate DV01s ({krd_sum:.2f}) differs from total DV01 "
                f"({dv01:.2f}) by {rel_diff:.1%}. Expected < 10%."
            )

    # 5. Par rate range: between 0% and 20%
    if par_rate <= 0 or par_rate >= 0.20:
        warnings.append(
            f"Par rate ({par_rate:.4%}) is outside the expected range (0%, 20%). "
            "Verify market data inputs."
        )

    return warnings
