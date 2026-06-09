from datetime import date
import math
import pytest

from pricing_lib.conventions import (
    act_360,
    act_365,
    thirty_360,
    year_fraction,
    compounding_factor,
    discount_factor,
)


class TestAct360:
    def test_half_year_182_days(self):
        result = act_360(date(2024, 1, 1), date(2024, 7, 1))
        assert abs(result - 182 / 360) < 1e-10

    def test_full_year_leap(self):
        # 2024 is a leap year: 366 days
        result = act_360(date(2024, 1, 1), date(2025, 1, 1))
        assert abs(result - 366 / 360) < 1e-10

    def test_same_date_zero(self):
        assert act_360(date(2024, 6, 1), date(2024, 6, 1)) == 0.0

    def test_one_month_31_days(self):
        result = act_360(date(2024, 1, 1), date(2024, 2, 1))
        assert abs(result - 31 / 360) < 1e-10


class TestAct365:
    def test_half_year_182_days(self):
        result = act_365(date(2024, 1, 1), date(2024, 7, 1))
        assert abs(result - 182 / 365) < 1e-10

    def test_full_year_non_leap(self):
        result = act_365(date(2023, 1, 1), date(2024, 1, 1))
        assert abs(result - 365 / 365) < 1e-10

    def test_same_date_zero(self):
        assert act_365(date(2024, 3, 15), date(2024, 3, 15)) == 0.0

    def test_full_year_leap(self):
        result = act_365(date(2024, 1, 1), date(2025, 1, 1))
        assert abs(result - 366 / 365) < 1e-10


class TestThirty360:
    def test_exactly_half_year(self):
        result = thirty_360(date(2024, 1, 1), date(2024, 7, 1))
        assert abs(result - 0.5) < 1e-10

    def test_exactly_one_year(self):
        result = thirty_360(date(2024, 1, 1), date(2025, 1, 1))
        assert abs(result - 1.0) < 1e-10

    def test_month_end_adjustment(self):
        # Jan 31 -> Feb 28: d1 capped at 30, d2 stays 28
        result = thirty_360(date(2024, 1, 31), date(2024, 2, 28))
        expected = (30 * (2 - 1) + (28 - 30)) / 360  # = (30-2)/360
        assert abs(result - expected) < 1e-10

    def test_same_date_zero(self):
        assert thirty_360(date(2024, 6, 15), date(2024, 6, 15)) == 0.0


class TestYearFraction:
    def test_act360(self):
        r = year_fraction(date(2024, 1, 1), date(2024, 7, 1), "act/360")
        assert abs(r - 182 / 360) < 1e-10

    def test_act365(self):
        r = year_fraction(date(2024, 1, 1), date(2024, 7, 1), "act/365")
        assert abs(r - 182 / 365) < 1e-10

    def test_thirty360(self):
        r = year_fraction(date(2024, 1, 1), date(2025, 1, 1), "30/360")
        assert abs(r - 1.0) < 1e-10

    def test_alias_actual_360(self):
        r = year_fraction(date(2024, 1, 1), date(2024, 7, 1), "actual/360")
        assert abs(r - 182 / 360) < 1e-10

    def test_end_before_start_raises(self):
        with pytest.raises(ValueError, match="end"):
            year_fraction(date(2024, 7, 1), date(2024, 1, 1))

    def test_unknown_convention_raises(self):
        with pytest.raises(ValueError, match="Unknown"):
            year_fraction(date(2024, 1, 1), date(2024, 7, 1), "fake/convention")


class TestCompoundingFactor:
    def test_annual_one_year(self):
        result = compounding_factor(0.05, 1.0, 1)
        assert abs(result - 1.05) < 1e-10

    def test_semiannual_one_year(self):
        result = compounding_factor(0.05, 1.0, 2)
        assert abs(result - (1.025 ** 2)) < 1e-10

    def test_zero_time(self):
        assert compounding_factor(0.05, 0.0, 4) == 1.0

    def test_zero_rate(self):
        assert compounding_factor(0.0, 5.0, 12) == 1.0

    def test_invalid_frequency(self):
        with pytest.raises(ValueError):
            compounding_factor(0.05, 1.0, 0)


class TestDiscountFactor:
    def test_continuous_known_value(self):
        result = discount_factor(0.05, 1.0, "continuous")
        assert abs(result - math.exp(-0.05)) < 1e-10

    def test_annual(self):
        result = discount_factor(0.05, 1.0, "annual")
        assert abs(result - 1 / 1.05) < 1e-10

    def test_semi_annual(self):
        result = discount_factor(0.05, 0.5, "semi-annual")
        assert abs(result - 1 / (1.025)) < 1e-10

    def test_zero_time_gives_one(self):
        assert discount_factor(0.1, 0.0) == 1.0

    def test_negative_time_raises(self):
        with pytest.raises(ValueError, match="time"):
            discount_factor(0.05, -1.0)

    def test_unknown_compounding_raises(self):
        with pytest.raises(ValueError, match="Unknown"):
            discount_factor(0.05, 1.0, "weekly")  # type: ignore

    def test_default_is_continuous(self):
        r1 = discount_factor(0.05, 2.0)
        r2 = discount_factor(0.05, 2.0, "continuous")
        assert r1 == r2
