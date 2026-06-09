"""Greeks for IRS — DV01 and key rate durations via bump-and-reprice."""

from __future__ import annotations

from pricing_lib.curves import Curve, bootstrap_yield_curve
from pricing_lib.pricers import price_irs

_BUMP_BPS = 1.0  # 1 basis point


def _base_npv(instrument: dict, curve: Curve) -> float:
    return price_irs(
        notional=instrument["notional"],
        fixed_rate=instrument["fixed_rate"],
        tenor_years=instrument["tenor_years"],
        fixed_frequency=instrument["fixed_frequency"],
        floating_frequency=instrument["floating_frequency"],
        curve=curve,
        pay_fixed=instrument.get("pay_fixed", True),
    )["npv"]


def compute_dv01(instrument: dict, curve: Curve) -> float:
    """Change in NPV for a 1bp parallel upward shift in the curve.

    Positive DV01 means the position gains value when rates rise (typical for
    a fixed-payer swap). Negative DV01 is typical for a fixed-receiver swap.

    Args:
        instrument: dict with keys: notional, fixed_rate, tenor_years,
                    fixed_frequency, floating_frequency, pay_fixed.
        curve: Bootstrapped discount curve.

    Returns:
        DV01 in currency units (same currency as notional).

    Raises:
        ValueError: If instrument dict is missing required keys.
    """
    _validate_instrument(instrument)
    base = _base_npv(instrument, curve)
    bumped_curve = curve.shift(_BUMP_BPS)
    bumped = _base_npv(instrument, bumped_curve)
    return bumped - base


def compute_key_rate_durations(
    instrument: dict,
    curve: Curve,
    key_tenors: list[float] | None = None,
) -> dict[float, float]:
    """Change in NPV for a 1bp shift at each individual key tenor.

    Each key rate duration is computed by bumping only the par rate at that
    tenor by 1bp, re-bootstrapping the full curve, and repricing.

    Args:
        instrument: dict with keys: notional, fixed_rate, tenor_years,
                    fixed_frequency, floating_frequency, pay_fixed.
        curve: Bootstrapped discount curve.
        key_tenors: Tenors at which to compute key rate DV01s. Defaults to
                    [1, 2, 3, 5, 7, 10]. Only tenors present in the curve's
                    par_rates are bumped; others are silently skipped.

    Returns:
        dict mapping each key tenor to its key rate DV01 in currency units.
    """
    _validate_instrument(instrument)
    if key_tenors is None:
        key_tenors = [1.0, 2.0, 3.0, 5.0, 7.0, 10.0]

    base = _base_npv(instrument, curve)
    bump_decimal = _BUMP_BPS / 10_000.0

    result: dict[float, float] = {}
    for kt in key_tenors:
        if kt not in curve.par_rates:
            continue
        bumped_rates = dict(curve.par_rates)
        bumped_rates[kt] = bumped_rates[kt] + bump_decimal
        bumped_curve = bootstrap_yield_curve(bumped_rates)
        bumped_npv = _base_npv(instrument, bumped_curve)
        result[kt] = bumped_npv - base

    return result


def _validate_instrument(instrument: dict) -> None:
    required = ("notional", "fixed_rate", "tenor_years", "fixed_frequency", "floating_frequency")
    missing = [k for k in required if k not in instrument]
    if missing:
        raise ValueError(f"Instrument dict missing required keys: {missing}")
