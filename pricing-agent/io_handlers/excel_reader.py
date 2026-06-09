"""Parse the input Excel file describing IRS instruments and market data."""

from __future__ import annotations

import openpyxl


_INSTRUMENT_COLUMNS = (
    "id", "type", "notional", "fixed_rate", "tenor_years",
    "fixed_frequency", "floating_frequency", "pay_fixed",
)
_MARKET_COLUMNS = ("tenor_years", "par_rate")


def read_input_file(path: str) -> dict:
    """Parse an IRS input Excel file into instruments and market data.

    Expected sheets:
      - 'Instruments': columns id, type, notional, fixed_rate, tenor_years,
        fixed_frequency, floating_frequency, pay_fixed.
      - 'MarketData': columns tenor_years, par_rate.

    Args:
        path: Absolute or relative path to the .xlsx file.

    Returns:
        dict with keys:
          - 'instruments': list of instrument dicts
          - 'market_data': dict mapping tenor (float) to par_rate (float)

    Raises:
        FileNotFoundError: If the file doesn't exist.
        ValueError: If required sheets or columns are missing.
    """
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
    except FileNotFoundError:
        raise FileNotFoundError(f"Input file not found: {path}")

    instruments = _parse_instruments(wb)
    market_data = _parse_market_data(wb)

    return {"instruments": instruments, "market_data": market_data}


def _parse_instruments(wb: openpyxl.Workbook) -> list[dict]:
    if "Instruments" not in wb.sheetnames:
        raise ValueError("Workbook is missing the 'Instruments' sheet.")
    ws = wb["Instruments"]

    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError("'Instruments' sheet is empty.")

    header = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    missing = [c for c in _INSTRUMENT_COLUMNS if c not in header]
    if missing:
        raise ValueError(f"'Instruments' sheet is missing columns: {missing}")

    idx = {col: header.index(col) for col in _INSTRUMENT_COLUMNS}
    instruments = []
    for row_num, row in enumerate(rows[1:], start=2):
        if all(v is None for v in row):
            continue
        inst = {
            "id": str(row[idx["id"]]).strip(),
            "type": str(row[idx["type"]]).strip(),
            "notional": float(row[idx["notional"]]),
            "fixed_rate": float(row[idx["fixed_rate"]]),
            "tenor_years": float(row[idx["tenor_years"]]),
            "fixed_frequency": int(row[idx["fixed_frequency"]]),
            "floating_frequency": int(row[idx["floating_frequency"]]),
            "pay_fixed": _parse_bool(row[idx["pay_fixed"]], row_num),
        }
        instruments.append(inst)

    if not instruments:
        raise ValueError("'Instruments' sheet has no data rows.")
    return instruments


def _parse_market_data(wb: openpyxl.Workbook) -> dict[float, float]:
    if "MarketData" not in wb.sheetnames:
        raise ValueError("Workbook is missing the 'MarketData' sheet.")
    ws = wb["MarketData"]

    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError("'MarketData' sheet is empty.")

    header = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    missing = [c for c in _MARKET_COLUMNS if c not in header]
    if missing:
        raise ValueError(f"'MarketData' sheet is missing columns: {missing}")

    t_idx = header.index("tenor_years")
    r_idx = header.index("par_rate")

    market_data: dict[float, float] = {}
    for row in rows[1:]:
        if row[t_idx] is None or row[r_idx] is None:
            continue
        market_data[float(row[t_idx])] = float(row[r_idx])

    if not market_data:
        raise ValueError("'MarketData' sheet has no data rows.")
    return market_data


def _parse_bool(value: object, row_num: int) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        v = value.strip().lower()
        if v in ("true", "yes", "1", "y"):
            return True
        if v in ("false", "no", "0", "n"):
            return False
    raise ValueError(f"Cannot parse pay_fixed value {value!r} at row {row_num}. Use TRUE/FALSE.")
