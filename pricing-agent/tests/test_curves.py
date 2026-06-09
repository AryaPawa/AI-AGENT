import math
import pytest

from pricing_lib.curves import bootstrap_yield_curve, Curve

SAMPLE_PAR_RATES = {
    1.0: 0.045,
    2.0: 0.043,
    3.0: 0.041,
    5.0: 0.039,
    7.0: 0.0385,
    10.0: 0.038,
}


@pytest.fixture
def curve() -> Curve:
    return bootstrap_yield_curve(SAMPLE_PAR_RATES)


class TestBootstrap:
    def test_df_at_zero_is_one(self, curve: Curve):
        assert curve.discount_factor(0.0) == 1.0

    def test_dfs_positive(self, curve: Curve):
        for t in [0.5, 1.0, 2.0, 3.0, 5.0, 7.0, 10.0]:
            assert curve.discount_factor(t) > 0

    def test_dfs_monotonically_decreasing(self, curve: Curve):
        times = [0.5, 1.0, 1.5, 2.0, 3.0, 5.0, 7.0, 10.0]
        dfs = [curve.discount_factor(t) for t in times]
        for i in range(len(dfs) - 1):
            assert dfs[i] > dfs[i + 1], f"DF not decreasing at t={times[i+1]}"

    def test_df_at_pillar_matches_bootstrapped(self, curve: Curve):
        for i, t in enumerate(curve.tenors):
            assert abs(curve.discount_factor(t) - curve.discount_factors[i]) < 1e-10

    def test_empty_rates_raises(self):
        with pytest.raises(ValueError, match="empty"):
            bootstrap_yield_curve({})

    def test_nonpositive_rate_raises(self):
        with pytest.raises(ValueError):
            bootstrap_yield_curve({1.0: -0.01})


class TestRoundTrip:
    """Build a curve, then verify each par swap reprices to NPV ≈ 0."""

    def _par_swap_npv(self, curve: Curve, tenor: float, par_rate: float) -> float:
        """Reprice a par swap using the curve. Returns NPV from fixed-payer perspective."""
        fixed_freq = 2
        tau = 1.0 / fixed_freq
        payment_times = [round(i * tau, 10) for i in range(1, round(tenor * fixed_freq) + 1)]

        fixed_pv = sum(par_rate * tau * curve.discount_factor(t) for t in payment_times)
        # Floating leg = notional * (1 - DF(T)) for single-curve world
        float_pv = 1.0 - curve.discount_factor(payment_times[-1])
        return float_pv - fixed_pv  # NPV from pay-fixed perspective

    def test_all_par_swaps_npv_near_zero(self, curve: Curve):
        for tenor, rate in SAMPLE_PAR_RATES.items():
            npv = self._par_swap_npv(curve, tenor, rate)
            assert abs(npv) < 1e-8, f"Par swap at {tenor}Y has NPV={npv:.2e}, expected ~0"


class TestZeroRate:
    def test_positive_rate(self, curve: Curve):
        z = curve.zero_rate(5.0)
        assert z > 0

    def test_consistency_with_df(self, curve: Curve):
        for t in [1.0, 2.0, 5.0, 10.0]:
            z = curve.zero_rate(t)
            df_from_z = math.exp(-z * t)
            assert abs(df_from_z - curve.discount_factor(t)) < 1e-10

    def test_zero_time_raises(self, curve: Curve):
        with pytest.raises(ValueError):
            curve.zero_rate(0.0)


class TestShift:
    def test_shift_100bp_raises_zero_rates(self, curve: Curve):
        shifted = curve.shift(100.0)
        for t in [1.0, 2.0, 5.0, 10.0]:
            z_base = curve.zero_rate(t)
            z_shifted = shifted.zero_rate(t)
            diff_bp = (z_shifted - z_base) * 10_000
            # Should be very close to 100bp, within 5bp numerical tolerance
            assert abs(diff_bp - 100.0) < 5.0, (
                f"At t={t}: base={z_base:.4%}, shifted={z_shifted:.4%}, diff={diff_bp:.1f}bp"
            )

    def test_shift_returns_new_curve(self, curve: Curve):
        shifted = curve.shift(1.0)
        assert shifted is not curve

    def test_zero_shift_identical_dfs(self, curve: Curve):
        shifted = curve.shift(0.0)
        for t, df_orig in zip(curve.tenors, curve.discount_factors):
            assert abs(shifted.discount_factor(t) - df_orig) < 1e-10

    def test_shift_preserves_par_rates_record(self, curve: Curve):
        shifted = curve.shift(50.0)
        for t, r in SAMPLE_PAR_RATES.items():
            assert abs(shifted.par_rates[t] - (r + 0.005)) < 1e-12
