"""Yield curve bootstrapping and interpolation for IRS pricing."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import ClassVar


@dataclass
class Curve:
    """Piecewise log-linear discount factor curve.

    Attributes:
        tenors: Sorted list of pillar tenors in years.
        discount_factors: Discount factor at each pillar (parallel to tenors).
        par_rates: Original par swap rates used to build this curve (for inspection).
    """

    tenors: list[float]
    discount_factors: list[float]
    par_rates: dict[float, float] = field(default_factory=dict)

    # Semi-annual fixed, quarterly floating assumed throughout (standard USD IRS).
    _FIXED_FREQ: ClassVar[int] = 2
    _FLOAT_FREQ: ClassVar[int] = 4

    def discount_factor(self, t: float) -> float:
        """Interpolate discount factor at time t using log-linear interpolation.

        Args:
            t: Time in years (must be >= 0).

        Returns:
            Discount factor in (0, 1].

        Raises:
            ValueError: If t < 0 or t exceeds the longest curve pillar.
        """
        if t < 0:
            raise ValueError(f"t must be >= 0, got {t}")
        if t == 0.0:
            return 1.0
        if t > self.tenors[-1] + 1e-9:
            raise ValueError(
                f"t={t} exceeds curve range [0, {self.tenors[-1]}]. "
                "Extend the curve with longer-tenor par rates."
            )
        # Clamp tiny overshoot from floating-point payment schedules.
        t = min(t, self.tenors[-1])

        tenors = self.tenors
        dfs = self.discount_factors

        if t <= tenors[0]:
            # Linear in log-DF from 0 (DF=1) to first pillar.
            log_df_0 = 0.0
            log_df_1 = math.log(dfs[0])
            w = t / tenors[0]
            return math.exp(log_df_0 + w * (log_df_1 - log_df_0))

        for i in range(len(tenors) - 1):
            if tenors[i] <= t <= tenors[i + 1]:
                t0, t1 = tenors[i], tenors[i + 1]
                log_df0 = math.log(dfs[i])
                log_df1 = math.log(dfs[i + 1])
                w = (t - t0) / (t1 - t0)
                return math.exp(log_df0 + w * (log_df1 - log_df0))

        # t == tenors[-1] (exact match after clamping)
        return dfs[-1]

    def zero_rate(self, t: float) -> float:
        """Continuously compounded zero rate at time t.

        Args:
            t: Time in years (must be > 0).

        Returns:
            Continuously compounded zero rate as a decimal (e.g. 0.045 for 4.5%).

        Raises:
            ValueError: If t <= 0.
        """
        if t <= 0:
            raise ValueError(f"t must be > 0 for zero rate, got {t}")
        df = self.discount_factor(t)
        return -math.log(df) / t

    def shift(self, bps: float) -> "Curve":
        """Return a new curve with all par rates shifted by bps basis points.

        Rebuilds the curve from scratch with shifted input rates.

        Args:
            bps: Shift in basis points (e.g. 1.0 means +1bp = +0.0001).

        Returns:
            A new Curve with shifted rates.
        """
        shift_decimal = bps / 10_000.0
        shifted_rates = {t: r + shift_decimal for t, r in self.par_rates.items()}
        return bootstrap_yield_curve(shifted_rates)


def bootstrap_yield_curve(par_swap_rates: dict[float, float]) -> Curve:
    """Build a discount factor curve by bootstrapping from par swap rates.

    Uses the par swap relationship:
        R * sum(DF_i * tau_i) = 1 - DF_T
    to solve for each successive discount factor in tenor order.

    Payment schedule assumes semi-annual fixed payments (standard USD IRS).
    Day-count is ACT/360 approximated as equal-spacing (tau = 1/frequency).

    Args:
        par_swap_rates: Mapping of tenor (years) to par swap rate (decimal).
                        E.g. {1.0: 0.045, 2.0: 0.043, 5.0: 0.039}.
                        At least one entry required.

    Returns:
        A Curve object with bootstrapped discount factors.

    Raises:
        ValueError: If par_swap_rates is empty or rates are non-positive.
    """
    if not par_swap_rates:
        raise ValueError("par_swap_rates must not be empty")

    sorted_tenors = sorted(par_swap_rates.keys())
    fixed_freq = 2  # semi-annual fixed leg

    bootstrapped_dfs: list[tuple[float, float]] = []  # (tenor, DF)

    def interp_df(t: float) -> float:
        """Interpolate from already-bootstrapped pillars (log-linear)."""
        if t <= 0:
            return 1.0
        if len(bootstrapped_dfs) == 0:
            return 1.0
        if t <= bootstrapped_dfs[0][0]:
            t0, df0 = bootstrapped_dfs[0]
            w = t / t0
            return math.exp(w * math.log(df0))
        for i in range(len(bootstrapped_dfs) - 1):
            t_lo, df_lo = bootstrapped_dfs[i]
            t_hi, df_hi = bootstrapped_dfs[i + 1]
            if t_lo <= t <= t_hi:
                w = (t - t_lo) / (t_hi - t_lo)
                return math.exp(math.log(df_lo) + w * (math.log(df_hi) - math.log(df_lo)))
        # Extrapolate flat in log-DF from the last pillar (only used intra-bootstrap).
        t_last, df_last = bootstrapped_dfs[-1]
        w = t / t_last
        return math.exp(w * math.log(df_last))

    for tenor in sorted_tenors:
        par_rate = par_swap_rates[tenor]
        if par_rate <= 0:
            raise ValueError(f"Par rate must be positive, got {par_rate} at tenor {tenor}")

        # Build fixed payment schedule: payments at 1/freq, 2/freq, ..., tenor
        tau = 1.0 / fixed_freq
        payment_times = [round(i * tau, 10) for i in range(1, round(tenor * fixed_freq) + 1)]
        interior_times = payment_times[:-1]

        def interp_df_with_estimate(t: float, df_T_est: float) -> float:
            """Interpolate using known pillars plus a provisional estimate for current tenor."""
            if t <= 0:
                return 1.0
            # If t is covered by already-bootstrapped pillars, use them directly.
            if bootstrapped_dfs and t <= bootstrapped_dfs[-1][0]:
                return interp_df(t)
            # Otherwise interpolate log-linearly from the last known pillar (or origin)
            # to the current tenor estimate.
            if bootstrapped_dfs:
                t0, df0 = bootstrapped_dfs[-1]
            else:
                t0, df0 = 0.0, 1.0
            t1, df1 = tenor, df_T_est
            if t1 <= t0:
                return df0
            w = (t - t0) / (t1 - t0)
            return math.exp(math.log(df0) + w * (math.log(df1) - math.log(df0)))

        # Iterative solve: DF_T appears in the annuity (via interior DFs interpolated
        # log-linearly between the last known pillar and DF_T itself).
        # Start from a simple continuous-rate estimate and iterate to fixed point.
        df_T = math.exp(-par_rate * tenor)
        for _ in range(50):
            annuity = sum(tau * interp_df_with_estimate(t, df_T) for t in interior_times)
            df_T_new = (1.0 - par_rate * annuity) / (1.0 + par_rate * tau)
            if abs(df_T_new - df_T) < 1e-14:
                df_T = df_T_new
                break
            df_T = df_T_new

        if df_T <= 0:
            raise ValueError(
                f"Bootstrapped DF at tenor {tenor} is non-positive ({df_T:.6f}). "
                "Check that par rates are reasonable."
            )

        bootstrapped_dfs.append((tenor, df_T))

    tenors_out = [t for t, _ in bootstrapped_dfs]
    dfs_out = [df for _, df in bootstrapped_dfs]

    return Curve(tenors=tenors_out, discount_factors=dfs_out, par_rates=par_swap_rates)
