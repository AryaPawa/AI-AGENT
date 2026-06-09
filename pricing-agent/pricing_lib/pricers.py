"""IRS pricing functions."""

from __future__ import annotations

from pricing_lib.curves import Curve


def price_irs(
    notional: float,
    fixed_rate: float,
    tenor_years: float,
    fixed_frequency: int,
    floating_frequency: int,
    curve: Curve,
    pay_fixed: bool = True,
) -> dict:
    """Price an interest rate swap using a discount curve.

    Uses the single-curve (OIS) framework:
    - Fixed leg PV: sum of notional * fixed_rate * tau_i * DF(t_i) over fixed payment dates.
    - Floating leg PV: notional * (1 - DF(T_n)) via the par bond identity.

    Args:
        notional: Notional principal in currency units (e.g. 10_000_000).
        fixed_rate: Annual fixed rate as a decimal (e.g. 0.035 for 3.5%).
        tenor_years: Swap maturity in years (e.g. 5.0).
        fixed_frequency: Fixed leg payments per year (e.g. 2 for semi-annual).
        floating_frequency: Floating leg payments per year (e.g. 4 for quarterly).
        curve: Bootstrapped discount curve.
        pay_fixed: True if we pay fixed / receive floating. False for the reverse.

    Returns:
        dict with keys:
          - npv: Net present value from the perspective of the pay_fixed party.
          - fixed_leg_pv: Present value of the fixed leg (always positive).
          - floating_leg_pv: Present value of the floating leg (always positive).
          - par_rate: Fixed rate that would make NPV = 0 given this curve.
          - cashflows: list of dicts describing each fixed payment
                       (keys: time, coupon_amount, pv).

    Raises:
        ValueError: If inputs are inconsistent or out of range.
    """
    if notional < 0:
        raise ValueError(f"notional must be >= 0, got {notional}")
    if tenor_years <= 0:
        raise ValueError(f"tenor_years must be > 0, got {tenor_years}")
    if fixed_frequency <= 0 or floating_frequency <= 0:
        raise ValueError("payment frequencies must be positive")
    if fixed_rate < 0:
        raise ValueError(f"fixed_rate must be >= 0, got {fixed_rate}")

    if notional == 0.0:
        return {
            "npv": 0.0,
            "fixed_leg_pv": 0.0,
            "floating_leg_pv": 0.0,
            "par_rate": _par_rate(tenor_years, fixed_frequency, curve),
            "cashflows": [],
        }

    # --- Fixed leg ---
    tau_fixed = 1.0 / fixed_frequency
    n_fixed = round(tenor_years * fixed_frequency)
    fixed_times = [round(i * tau_fixed, 10) for i in range(1, n_fixed + 1)]

    cashflows = []
    fixed_leg_pv = 0.0
    for t in fixed_times:
        df = curve.discount_factor(t)
        coupon = notional * fixed_rate * tau_fixed
        pv = coupon * df
        fixed_leg_pv += pv
        cashflows.append({"time": t, "coupon_amount": coupon, "pv": pv})

    # --- Floating leg (par bond identity: notional * (1 - DF(T_n))) ---
    df_maturity = curve.discount_factor(fixed_times[-1])
    floating_leg_pv = notional * (1.0 - df_maturity)

    # --- Par rate ---
    par = _par_rate(tenor_years, fixed_frequency, curve)

    # --- NPV ---
    # From pay-fixed perspective: we receive floating, pay fixed.
    if pay_fixed:
        npv = floating_leg_pv - fixed_leg_pv
    else:
        npv = fixed_leg_pv - floating_leg_pv

    return {
        "npv": npv,
        "fixed_leg_pv": fixed_leg_pv,
        "floating_leg_pv": floating_leg_pv,
        "par_rate": par,
        "cashflows": cashflows,
    }


def _par_rate(tenor_years: float, fixed_frequency: int, curve: Curve) -> float:
    """Compute the par fixed rate for this tenor and curve.

    par_rate = (1 - DF(T_n)) / sum(tau_i * DF(t_i))
    """
    tau = 1.0 / fixed_frequency
    n = round(tenor_years * fixed_frequency)
    payment_times = [round(i * tau, 10) for i in range(1, n + 1)]
    annuity = sum(tau * curve.discount_factor(t) for t in payment_times)
    df_T = curve.discount_factor(payment_times[-1])
    if annuity <= 0:
        raise ValueError("Annuity is non-positive — curve may be degenerate")
    return (1.0 - df_T) / annuity
