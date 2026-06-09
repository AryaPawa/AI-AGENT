"""Day-count conventions, compounding factors, and year-fraction helpers."""

from __future__ import annotations

import math
from datetime import date
from typing import Literal


CompoundingType = Literal["continuous", "annual", "semi-annual", "quarterly", "monthly"]


def act_360(start: date, end: date) -> float:
    """Actual/360 day-count fraction.

    >>> from datetime import date
    >>> round(act_360(date(2024, 1, 1), date(2024, 7, 1)), 6)
    0.505556
    >>> round(act_360(date(2024, 1, 1), date(2025, 1, 1)), 6)
    1.016667
    >>> act_360(date(2024, 1, 1), date(2024, 1, 1))
    0.0
    """
    return (end - start).days / 360.0


def act_365(start: date, end: date) -> float:
    """Actual/365 Fixed day-count fraction.

    >>> from datetime import date
    >>> round(act_365(date(2024, 1, 1), date(2024, 7, 1)), 6)
    0.49863
    >>> round(act_365(date(2024, 1, 1), date(2025, 1, 1)), 6)
    1.002740
    >>> act_365(date(2024, 1, 1), date(2024, 1, 1))
    0.0
    """
    return (end - start).days / 365.0


def thirty_360(start: date, end: date) -> float:
    """30/360 US (Bond Basis) day-count fraction.

    Treats each month as 30 days, year as 360 days.

    >>> from datetime import date
    >>> round(thirty_360(date(2024, 1, 1), date(2024, 7, 1)), 6)
    0.5
    >>> round(thirty_360(date(2024, 1, 1), date(2025, 1, 1)), 6)
    1.0
    >>> round(thirty_360(date(2024, 1, 31), date(2024, 2, 28)), 6)
    0.077778
    """
    d1 = min(start.day, 30)
    d2 = min(end.day, 30) if d1 == 30 else end.day
    return (360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)) / 360.0


_CONVENTION_MAP = {
    "act/360": act_360,
    "act360": act_360,
    "actual/360": act_360,
    "act/365": act_365,
    "act365": act_365,
    "actual/365": act_365,
    "30/360": thirty_360,
    "30360": thirty_360,
    "bond": thirty_360,
}


def year_fraction(start: date, end: date, convention: str = "act/360") -> float:
    """Year fraction between two dates using the named day-count convention.

    Args:
        start: Start date.
        end: End date (must be >= start).
        convention: One of 'act/360', 'act/365', '30/360' (case-insensitive).

    Returns:
        Year fraction as a float.

    Raises:
        ValueError: If end < start or convention is unknown.

    >>> from datetime import date
    >>> round(year_fraction(date(2024, 1, 1), date(2024, 7, 1), 'act/360'), 6)
    0.505556
    >>> round(year_fraction(date(2024, 1, 1), date(2025, 1, 1), '30/360'), 6)
    1.0
    >>> round(year_fraction(date(2024, 1, 1), date(2024, 7, 1), 'act/365'), 6)
    0.49863
    """
    if end < start:
        raise ValueError(f"end ({end}) must be >= start ({start})")
    key = convention.lower().strip()
    fn = _CONVENTION_MAP.get(key)
    if fn is None:
        raise ValueError(f"Unknown day-count convention: {convention!r}. Use one of {list(_CONVENTION_MAP)}")
    return fn(start, end)


def compounding_factor(rate: float, time: float, frequency: int) -> float:
    """Compound growth factor for periodic compounding.

    Args:
        rate: Annual interest rate (e.g. 0.05 for 5%).
        time: Time in years.
        frequency: Compounding periods per year (e.g. 2 for semi-annual, 4 for quarterly).

    Returns:
        (1 + rate/frequency)^(frequency * time)

    Raises:
        ValueError: If frequency <= 0.

    >>> round(compounding_factor(0.05, 1.0, 1), 8)
    1.05
    >>> round(compounding_factor(0.05, 1.0, 2), 8)
    1.05062516
    >>> round(compounding_factor(0.05, 0.0, 4), 8)
    1.0
    """
    if frequency <= 0:
        raise ValueError(f"frequency must be positive, got {frequency}")
    return (1.0 + rate / frequency) ** (frequency * time)


def discount_factor(rate: float, time: float, compounding: CompoundingType = "continuous") -> float:
    """Discount factor: present value of $1 received at time t.

    Args:
        rate: Annual interest rate (e.g. 0.05 for 5%).
        time: Time in years.
        compounding: Compounding convention — 'continuous', 'annual', 'semi-annual',
                     'quarterly', or 'monthly'.

    Returns:
        Discount factor in (0, 1] for positive rates and non-negative time.

    Raises:
        ValueError: If time < 0 or compounding is unknown.

    >>> round(discount_factor(0.05, 1.0, 'continuous'), 8)
    0.95122942
    >>> round(discount_factor(0.05, 1.0, 'annual'), 8)
    0.95238095
    >>> round(discount_factor(0.05, 0.5, 'semi-annual'), 8)
    0.97590007
    """
    if time < 0:
        raise ValueError(f"time must be >= 0, got {time}")
    if compounding == "continuous":
        return math.exp(-rate * time)
    freq_map = {"annual": 1, "semi-annual": 2, "quarterly": 4, "monthly": 12}
    freq = freq_map.get(compounding)
    if freq is None:
        raise ValueError(f"Unknown compounding: {compounding!r}. Use one of {list(freq_map) + ['continuous']}")
    return 1.0 / compounding_factor(rate, time, freq)
