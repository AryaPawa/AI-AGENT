"""Generate tests/fixtures/sample_irs.xlsx programmatically.

Run from the pricing-agent directory:
    python tests/fixtures/build_sample.py
"""

import os
import openpyxl
from openpyxl.styles import Font, PatternFill

OUTPUT = os.path.join(os.path.dirname(__file__), "sample_irs.xlsx")


def build_sample() -> str:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    # --- Instruments sheet ---
    ws_inst = wb.create_sheet("Instruments")
    inst_headers = [
        "id", "type", "notional", "fixed_rate", "tenor_years",
        "fixed_frequency", "floating_frequency", "pay_fixed",
    ]
    ws_inst.append(inst_headers)
    ws_inst.append([
        "IRS-001", "IRS", 10_000_000, 0.035, 5.0, 2, 4, True,
    ])
    ws_inst.append([
        "IRS-002", "IRS", 5_000_000, 0.040, 3.0, 2, 4, False,
    ])

    # --- MarketData sheet ---
    ws_md = wb.create_sheet("MarketData")
    ws_md.append(["tenor_years", "par_rate"])
    for tenor, rate in [
        (1.0, 0.045),
        (2.0, 0.043),
        (3.0, 0.041),
        (5.0, 0.039),
        (7.0, 0.0385),
        (10.0, 0.038),
    ]:
        ws_md.append([tenor, rate])

    wb.save(OUTPUT)
    print(f"Sample file written: {OUTPUT}")
    return OUTPUT


if __name__ == "__main__":
    build_sample()
