"""Write IRS pricing results to an Excel workbook."""

from __future__ import annotations

from datetime import datetime

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


_HEADER_FILL = PatternFill("solid", fgColor="1F3864")
_HEADER_FONT = Font(color="FFFFFF", bold=True)
_ALT_FILL = PatternFill("solid", fgColor="DCE6F1")


def write_results(
    output_path: str,
    instruments: list[dict],
    results: list[dict],
    greeks_list: list[dict],
    warnings_list: list[list[str]],
    curve,
) -> str:
    """Write pricing results to an Excel file.

    Args:
        output_path: Path for the output .xlsx file.
        instruments: List of instrument dicts (from excel_reader).
        results: List of price_irs() output dicts, parallel to instruments.
        greeks_list: List of greeks dicts (dv01, key_rate_durations), parallel.
        warnings_list: List of validation warning lists, parallel.
        curve: Bootstrapped Curve object.

    Returns:
        The output_path string (for confirmation).
    """
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    _write_summary(wb, instruments, results, greeks_list, warnings_list)
    _write_cashflows(wb, instruments, results)
    _write_curve(wb, curve)

    wb.save(output_path)
    return output_path


def _write_summary(wb, instruments, results, greeks_list, warnings_list):
    ws = wb.create_sheet("Summary")
    headers = [
        "ID", "Type", "Notional", "Fixed Rate", "Tenor (Y)", "Pay Fixed",
        "NPV", "Fixed Leg PV", "Floating Leg PV", "Par Rate",
        "DV01", "Validation",
    ]
    _write_header_row(ws, 1, headers)

    for i, (inst, res, gk, warns) in enumerate(
        zip(instruments, results, greeks_list, warnings_list), start=2
    ):
        row = [
            inst["id"],
            inst["type"],
            inst["notional"],
            inst["fixed_rate"],
            inst["tenor_years"],
            "Pay Fixed" if inst.get("pay_fixed", True) else "Receive Fixed",
            res["npv"],
            res["fixed_leg_pv"],
            res["floating_leg_pv"],
            res["par_rate"],
            gk.get("dv01", ""),
            "OK" if not warns else f"{len(warns)} warning(s)",
        ]
        for col, val in enumerate(row, start=1):
            cell = ws.cell(row=i, column=col, value=val)
            if i % 2 == 0:
                cell.fill = _ALT_FILL
            if col in (3, 7, 8, 9, 11):
                cell.number_format = "#,##0.00"
            if col in (4, 10):
                cell.number_format = "0.0000%"

    _autofit_columns(ws)


def _write_cashflows(wb, instruments, results):
    ws = wb.create_sheet("Cashflows")
    headers = ["Instrument ID", "Time (Y)", "Coupon Amount", "Present Value"]
    _write_header_row(ws, 1, headers)

    row_num = 2
    for inst, res in zip(instruments, results):
        for cf in res.get("cashflows", []):
            row = [inst["id"], cf["time"], cf["coupon_amount"], cf["pv"]]
            for col, val in enumerate(row, start=1):
                cell = ws.cell(row=row_num, column=col, value=val)
                if row_num % 2 == 0:
                    cell.fill = _ALT_FILL
                if col in (3, 4):
                    cell.number_format = "#,##0.00"
            row_num += 1

    _autofit_columns(ws)


def _write_curve(wb, curve):
    ws = wb.create_sheet("Curve")
    headers = ["Tenor (Y)", "Par Rate", "Discount Factor", "Zero Rate (cont.)"]
    _write_header_row(ws, 1, headers)

    for i, (t, df) in enumerate(zip(curve.tenors, curve.discount_factors), start=2):
        par = curve.par_rates.get(t, "")
        zero = curve.zero_rate(t)
        row = [t, par, df, zero]
        for col, val in enumerate(row, start=1):
            cell = ws.cell(row=i, column=col, value=val)
            if i % 2 == 0:
                cell.fill = _ALT_FILL
            if col in (2, 4):
                cell.number_format = "0.0000%"
            if col == 3:
                cell.number_format = "0.000000"

    _autofit_columns(ws)


def _write_header_row(ws, row_num: int, headers: list[str]) -> None:
    for col, h in enumerate(headers, start=1):
        cell = ws.cell(row=row_num, column=col, value=h)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center")


def _autofit_columns(ws) -> None:
    for col in ws.columns:
        max_len = max((len(str(c.value)) for c in col if c.value is not None), default=8)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max_len + 4, 30)
