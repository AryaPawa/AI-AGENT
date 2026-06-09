import pytest
from pricing_lib.curves import bootstrap_yield_curve, Curve
from pricing_lib.pricers import price_irs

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


class TestParSwapNPV:
    def test_par_swap_npv_near_zero(self, curve: Curve):
        par = 0.039  # 5Y par rate
        result = price_irs(
            notional=NOTIONAL,
            fixed_rate=par,
            tenor_years=5.0,
            fixed_frequency=2,
            floating_frequency=4,
            curve=curve,
            pay_fixed=True,
        )
        assert abs(result["npv"]) < 1.0, f"Par swap NPV too large: {result['npv']:.2f}"

    def test_par_rate_matches_input(self, curve: Curve):
        result = price_irs(NOTIONAL, 0.039, 5.0, 2, 4, curve)
        assert abs(result["par_rate"] - 0.039) < 1e-6

    def test_all_par_tenors_npv_near_zero(self, curve: Curve):
        for tenor, rate in PAR_RATES.items():
            result = price_irs(NOTIONAL, rate, tenor, 2, 4, curve)
            # NPV should be < 0.01% of notional for a par swap
            assert abs(result["npv"]) < NOTIONAL * 0.0001, (
                f"At {tenor}Y: NPV={result['npv']:.2f}, par_rate={result['par_rate']:.4%}"
            )


class TestNPVSign:
    def test_pay_fixed_flip_sign(self, curve: Curve):
        r_above_par = 0.050  # above the 5Y par rate of 3.9%
        result_pay = price_irs(NOTIONAL, r_above_par, 5.0, 2, 4, curve, pay_fixed=True)
        result_recv = price_irs(NOTIONAL, r_above_par, 5.0, 2, 4, curve, pay_fixed=False)
        assert abs(result_pay["npv"] + result_recv["npv"]) < 1e-6, "NPVs should be negatives of each other"

    def test_above_par_pay_fixed_negative_npv(self, curve: Curve):
        # Fixed rate > par => fixed leg is expensive => NPV < 0 for fixed payer
        result = price_irs(NOTIONAL, 0.060, 5.0, 2, 4, curve, pay_fixed=True)
        assert result["npv"] < 0

    def test_below_par_pay_fixed_positive_npv(self, curve: Curve):
        # Fixed rate < par => fixed leg is cheap => NPV > 0 for fixed payer
        result = price_irs(NOTIONAL, 0.010, 5.0, 2, 4, curve, pay_fixed=True)
        assert result["npv"] > 0


class TestZeroNotional:
    def test_zero_notional_all_zeros(self, curve: Curve):
        result = price_irs(0.0, 0.039, 5.0, 2, 4, curve)
        assert result["npv"] == 0.0
        assert result["fixed_leg_pv"] == 0.0
        assert result["floating_leg_pv"] == 0.0
        assert result["cashflows"] == []


class TestCashflows:
    def test_cashflow_count(self, curve: Curve):
        result = price_irs(NOTIONAL, 0.039, 5.0, 2, 4, curve)
        # 5 years * 2 payments/year = 10 fixed cashflows
        assert len(result["cashflows"]) == 10

    def test_cashflow_times(self, curve: Curve):
        result = price_irs(NOTIONAL, 0.039, 5.0, 2, 4, curve)
        times = [cf["time"] for cf in result["cashflows"]]
        expected = [0.5 * i for i in range(1, 11)]
        for t, e in zip(times, expected):
            assert abs(t - e) < 1e-9

    def test_cashflow_coupon_amount(self, curve: Curve):
        result = price_irs(NOTIONAL, 0.04, 1.0, 2, 4, curve)
        for cf in result["cashflows"]:
            assert abs(cf["coupon_amount"] - NOTIONAL * 0.04 * 0.5) < 1e-6


class TestInputValidation:
    def test_negative_notional_raises(self, curve: Curve):
        with pytest.raises(ValueError):
            price_irs(-1_000_000, 0.039, 5.0, 2, 4, curve)

    def test_zero_tenor_raises(self, curve: Curve):
        with pytest.raises(ValueError):
            price_irs(NOTIONAL, 0.039, 0.0, 2, 4, curve)

    def test_negative_fixed_rate_raises(self, curve: Curve):
        with pytest.raises(ValueError):
            price_irs(NOTIONAL, -0.01, 5.0, 2, 4, curve)
