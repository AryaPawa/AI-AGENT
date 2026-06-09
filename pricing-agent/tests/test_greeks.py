import pytest
from pricing_lib.curves import bootstrap_yield_curve, Curve
from pricing_lib.greeks import compute_dv01, compute_key_rate_durations

PAR_RATES = {
    1.0: 0.045,
    2.0: 0.043,
    3.0: 0.041,
    5.0: 0.039,
    7.0: 0.0385,
    10.0: 0.038,
}
NOTIONAL = 10_000_000.0


@pytest.fixture
def curve() -> Curve:
    return bootstrap_yield_curve(PAR_RATES)


def make_instrument(tenor: float = 5.0, pay_fixed: bool = True, notional: float = NOTIONAL) -> dict:
    par = PAR_RATES.get(tenor, 0.039)
    return {
        "notional": notional,
        "fixed_rate": par,
        "tenor_years": tenor,
        "fixed_frequency": 2,
        "floating_frequency": 4,
        "pay_fixed": pay_fixed,
    }


class TestDV01:
    def test_pay_fixed_positive_dv01(self, curve: Curve):
        # Fixed payer: when rates rise, floating leg becomes more valuable => NPV rises
        inst = make_instrument(5.0, pay_fixed=True)
        dv01 = compute_dv01(inst, curve)
        assert dv01 > 0, f"Expected positive DV01 for pay-fixed, got {dv01:.2f}"

    def test_receive_fixed_negative_dv01(self, curve: Curve):
        inst = make_instrument(5.0, pay_fixed=False)
        dv01 = compute_dv01(inst, curve)
        assert dv01 < 0, f"Expected negative DV01 for receive-fixed, got {dv01:.2f}"

    def test_doubling_notional_doubles_dv01(self, curve: Curve):
        inst1 = make_instrument(5.0, notional=NOTIONAL)
        inst2 = make_instrument(5.0, notional=NOTIONAL * 2)
        dv01_1 = compute_dv01(inst1, curve)
        dv01_2 = compute_dv01(inst2, curve)
        assert abs(dv01_2 - 2 * dv01_1) < 1.0, f"Doubling notional should double DV01: {dv01_1:.2f} vs {dv01_2:.2f}"

    def test_1y_smaller_dv01_than_10y(self, curve: Curve):
        inst_1y = make_instrument(1.0)
        inst_10y = make_instrument(10.0)
        dv01_1y = abs(compute_dv01(inst_1y, curve))
        dv01_10y = abs(compute_dv01(inst_10y, curve))
        assert dv01_1y < dv01_10y, f"1Y DV01 ({dv01_1y:.2f}) should be < 10Y DV01 ({dv01_10y:.2f})"

    def test_missing_key_raises(self, curve: Curve):
        with pytest.raises(ValueError, match="missing"):
            compute_dv01({"notional": 1e6}, curve)


class TestKeyRateDurations:
    def test_sum_approx_equals_dv01(self, curve: Curve):
        inst = make_instrument(5.0)
        dv01 = compute_dv01(inst, curve)
        krd = compute_key_rate_durations(inst, curve)
        krd_sum = sum(krd.values())
        assert abs(krd_sum - dv01) / abs(dv01) < 0.05, (
            f"Sum of KRDs ({krd_sum:.2f}) differs from DV01 ({dv01:.2f}) by > 5%"
        )

    def test_keys_match_available_tenors(self, curve: Curve):
        inst = make_instrument(5.0)
        krd = compute_key_rate_durations(inst, curve)
        for t in krd:
            assert t in curve.par_rates

    def test_custom_key_tenors(self, curve: Curve):
        inst = make_instrument(5.0)
        krd = compute_key_rate_durations(inst, curve, key_tenors=[2.0, 5.0])
        assert set(krd.keys()) == {2.0, 5.0}

    def test_tenor_not_in_curve_skipped(self, curve: Curve):
        inst = make_instrument(5.0)
        krd = compute_key_rate_durations(inst, curve, key_tenors=[4.0])
        assert krd == {}

    def test_dominant_krd_near_maturity(self, curve: Curve):
        # For a 5Y swap, the 5Y key rate should dominate
        inst = make_instrument(5.0)
        krd = compute_key_rate_durations(inst, curve)
        assert abs(krd.get(5.0, 0)) > abs(krd.get(1.0, 0)), "5Y KRD should dominate for a 5Y swap"
