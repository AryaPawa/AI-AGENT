import pytest
from pricing_lib.curves import bootstrap_yield_curve
from pricing_lib.greeks import compute_dv01, compute_key_rate_durations
from pricing_lib.pricers import price_irs
from pricing_lib.validation import validate_irs_result

PAR_RATES = {
    1.0: 0.045,
    2.0: 0.043,
    3.0: 0.041,
    5.0: 0.039,
    7.0: 0.0385,
    10.0: 0.038,
}
NOTIONAL = 10_000_000.0


def make_clean_greeks(instrument, curve):
    dv01 = compute_dv01(instrument, curve)
    krd = compute_key_rate_durations(instrument, curve)
    return {"dv01": dv01, "key_rate_durations": krd}


class TestCleanValidation:
    def test_par_swap_no_warnings(self):
        curve = bootstrap_yield_curve(PAR_RATES)
        inst = {
            "notional": NOTIONAL,
            "fixed_rate": 0.039,
            "tenor_years": 5.0,
            "fixed_frequency": 2,
            "floating_frequency": 4,
            "pay_fixed": True,
        }
        result = price_irs(**{k: inst[k] for k in ["notional", "fixed_rate", "tenor_years",
                                                     "fixed_frequency", "floating_frequency"]},
                           curve=curve, pay_fixed=True)
        greeks = make_clean_greeks(inst, curve)
        warnings = validate_irs_result(inst, result, greeks)
        assert warnings == [], f"Unexpected warnings: {warnings}"


class TestNPVMagnitudeCheck:
    def test_npv_exceeds_notional_warns(self):
        inst = {"notional": 1_000.0, "fixed_rate": 0.039, "tenor_years": 5.0,
                "fixed_frequency": 2, "floating_frequency": 4, "pay_fixed": True}
        result = {"npv": 5_000.0, "par_rate": 0.039}
        greeks = {"dv01": 0.5, "key_rate_durations": {5.0: 0.5}}
        warnings = validate_irs_result(inst, result, greeks)
        assert any("magnitude" in w.lower() for w in warnings)

    def test_small_npv_no_warning(self):
        inst = {"notional": NOTIONAL, "fixed_rate": 0.039, "tenor_years": 5.0,
                "fixed_frequency": 2, "floating_frequency": 4, "pay_fixed": True}
        result = {"npv": 100.0, "par_rate": 0.039}
        greeks = {"dv01": 4500.0, "key_rate_durations": {5.0: 4500.0}}
        warnings = validate_irs_result(inst, result, greeks)
        assert not any("magnitude" in w.lower() for w in warnings)


class TestDV01SignCheck:
    def test_pay_fixed_negative_dv01_warns(self):
        inst = {"notional": NOTIONAL, "fixed_rate": 0.039, "tenor_years": 5.0,
                "fixed_frequency": 2, "floating_frequency": 4, "pay_fixed": True}
        result = {"npv": 0.0, "par_rate": 0.039}
        greeks = {"dv01": -4500.0, "key_rate_durations": {5.0: -4500.0}}
        warnings = validate_irs_result(inst, result, greeks)
        assert any("negative" in w.lower() for w in warnings)

    def test_receive_fixed_positive_dv01_warns(self):
        inst = {"notional": NOTIONAL, "fixed_rate": 0.039, "tenor_years": 5.0,
                "fixed_frequency": 2, "floating_frequency": 4, "pay_fixed": False}
        result = {"npv": 0.0, "par_rate": 0.039}
        greeks = {"dv01": 4500.0, "key_rate_durations": {5.0: 4500.0}}
        warnings = validate_irs_result(inst, result, greeks)
        assert any("positive" in w.lower() for w in warnings)


class TestDV01MagnitudeCheck:
    def test_dv01_too_small_warns(self):
        inst = {"notional": NOTIONAL, "fixed_rate": 0.039, "tenor_years": 5.0,
                "fixed_frequency": 2, "floating_frequency": 4, "pay_fixed": True}
        result = {"npv": 0.0, "par_rate": 0.039}
        greeks = {"dv01": 1.0, "key_rate_durations": {}}  # way too small
        warnings = validate_irs_result(inst, result, greeks)
        assert any("lower sanity" in w for w in warnings)

    def test_dv01_too_large_warns(self):
        inst = {"notional": NOTIONAL, "fixed_rate": 0.039, "tenor_years": 5.0,
                "fixed_frequency": 2, "floating_frequency": 4, "pay_fixed": True}
        result = {"npv": 0.0, "par_rate": 0.039}
        greeks = {"dv01": 999_999.0, "key_rate_durations": {}}  # way too large
        warnings = validate_irs_result(inst, result, greeks)
        assert any("upper sanity" in w for w in warnings)


class TestKRDSumCheck:
    def test_krd_sum_diverges_warns(self):
        inst = {"notional": NOTIONAL, "fixed_rate": 0.039, "tenor_years": 5.0,
                "fixed_frequency": 2, "floating_frequency": 4, "pay_fixed": True}
        result = {"npv": 0.0, "par_rate": 0.039}
        greeks = {"dv01": 4500.0, "key_rate_durations": {1.0: 1.0, 5.0: 1.0}}
        warnings = validate_irs_result(inst, result, greeks)
        assert any("key rate" in w.lower() for w in warnings)


class TestParRateCheck:
    def test_zero_par_rate_warns(self):
        inst = {"notional": NOTIONAL, "fixed_rate": 0.039, "tenor_years": 5.0,
                "fixed_frequency": 2, "floating_frequency": 4, "pay_fixed": True}
        result = {"npv": 0.0, "par_rate": 0.0}
        greeks = {"dv01": 4500.0, "key_rate_durations": {5.0: 4500.0}}
        warnings = validate_irs_result(inst, result, greeks)
        assert any("par rate" in w.lower() for w in warnings)

    def test_extreme_par_rate_warns(self):
        inst = {"notional": NOTIONAL, "fixed_rate": 0.039, "tenor_years": 5.0,
                "fixed_frequency": 2, "floating_frequency": 4, "pay_fixed": True}
        result = {"npv": 0.0, "par_rate": 0.25}
        greeks = {"dv01": 4500.0, "key_rate_durations": {5.0: 4500.0}}
        warnings = validate_irs_result(inst, result, greeks)
        assert any("par rate" in w.lower() for w in warnings)
