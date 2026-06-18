"""Tools for the Bloomberg market data ingestion node.

Reads an arbitrary analyst-supplied Excel file (any layout, any number of
sheets) and uses one LLM call to normalise whatever market data it finds into
a fixed internal schema, keyed by instrument type.

Design notes:
- Never raises — all failures are recorded in the audit log and left out of
  the schema rather than filled with fabricated values.
- One LLM call per file: classifies instrument types present AND extracts
  their data simultaneously, to minimise round trips and LLM surface area.
- The local Ollama fallback is known-unreliable for structured JSON on complex
  prompts; a malformed response is treated as an expected failure mode to log
  and move past, not a bug to chase.
- Source cell references (sheet!CellRef) are included in every extracted
  value so the audit log is fully traceable.
"""

from __future__ import annotations

import json
import re

import openpyxl
from openpyxl.utils import get_column_letter

from multi_agent.llm import get_llm

# Maximum cells dumped per sheet to keep the prompt within context limits.
_MAX_ROWS_PER_SHEET = 120
_MAX_COLS_PER_SHEET = 30

# ---------------------------------------------------------------------------
# Internal schema (DRAFT — pending quant sign-off).
# This string is embedded verbatim in the LLM prompt.
# ---------------------------------------------------------------------------
_SCHEMA_DESCRIPTION = """
{
  "irs_curve": {
    "currency": "string",
    "as_of": "string (ISO date or empty)",
    "points": [
      {"tenor": "string", "rate_pct": number, "source_sheet": "string", "source_cell": "string"}
    ]
  },
  "fx_forward": {
    "pair": "string (e.g. EURUSD)",
    "spot": number,
    "spot_source": {"sheet": "string", "cell": "string"},
    "points_in_pips": boolean,
    "forward_points": [
      {"tenor": "string", "value": number, "source_sheet": "string", "source_cell": "string"}
    ]
  },
  "fx_vanilla_option": {
    "pair": "string",
    "spot": number,
    "spot_source": {"sheet": "string", "cell": "string"},
    "domestic_curve": [
      {"tenor": "string", "rate_pct": number, "source_sheet": "string", "source_cell": "string"}
    ],
    "foreign_curve": [
      {"tenor": "string", "rate_pct": number, "source_sheet": "string", "source_cell": "string"}
    ],
    "vol_surface": [
      {"tenor": "string", "atm": number, "rr25": number, "bf25": number,
       "rr10": number, "bf10": number, "source_sheet": "string", "source_cell": "string"}
    ]
  },
  "fx_average_strike_option": "(same shape as fx_vanilla_option)",
  "equity_option": {
    "ticker": "string",
    "spot": number,
    "dividend_yield_pct": number,
    "spot_source": {"sheet": "string", "cell": "string"},
    "vol_surface": [
      {"strike": number, "expiry": "string", "implied_vol_pct": number,
       "source_sheet": "string", "source_cell": "string"}
    ]
  },
  "cds": {
    "reference_entity": "string",
    "seniority": "string",
    "recovery_rate_pct": number,
    "spread_curve": [
      {"tenor": "string", "spread_bps": number, "source_sheet": "string", "source_cell": "string"}
    ]
  }
}
"""

_PROMPT_TEMPLATE = """\
You are a financial data extraction assistant. Below is the raw content of an Excel file, \
one line per non-empty cell in the format:  SheetName!CellRef: value

Extract any market data you find into the JSON schema shown below.
Rules:
1. Only include top-level keys for instrument types actually present in the file. \
   Omit keys entirely for types not found.
2. Every numeric value must be accompanied by its source_sheet and source_cell fields, \
   taken verbatim from the cell reference in the dump below.
3. If you cannot confidently identify a value, omit it — do not guess or fabricate.
4. Return a single JSON object only. No markdown fences, no preamble, no explanation.

Schema:
{schema}

File contents ({n_cells} cells across {n_sheets} sheet(s)):
{contents}
"""


# ---------------------------------------------------------------------------
# Raw Excel reader
# ---------------------------------------------------------------------------

def read_excel_raw(path: str) -> dict:
    """Read every non-empty cell from every sheet of an Excel file.

    Args:
        path: Absolute or relative path to the .xlsx file.

    Returns:
        dict with keys:
          - "cells": list of {"sheet": str, "cell": str, "value": str}
          - "sheets": list of sheet names
          - "error": str if the file could not be opened (other keys absent)
    """
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
    except Exception as e:
        return {"error": f"Could not open {path}: {e}"}

    cells: list[dict] = []
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        for row_idx, row in enumerate(ws.iter_rows(
            min_row=1, max_row=_MAX_ROWS_PER_SHEET,
            max_col=_MAX_COLS_PER_SHEET,
            values_only=False,
        ), start=1):
            for cell in row:
                if cell.value is None:
                    continue
                col_letter = get_column_letter(cell.column)
                cell_ref = f"{col_letter}{cell.row}"
                cells.append({
                    "sheet": sheet_name,
                    "cell": cell_ref,
                    "value": str(cell.value),
                })

    return {"cells": cells, "sheets": wb.sheetnames}


# ---------------------------------------------------------------------------
# LLM extraction
# ---------------------------------------------------------------------------

def extract_market_data_llm(raw: dict) -> dict:
    """Call the LLM once to classify and extract market data from raw cell dump.

    Args:
        raw: Output of read_excel_raw().

    Returns:
        dict with keys:
          - "extracted": the parsed schema dict (may be empty on failure)
          - "audit_log": list of audit entries following the yfinance audit pattern
          - "llm_error": str if the LLM call or JSON parse failed (optional key)
    """
    audit_log: list[dict] = []

    if "error" in raw:
        audit_log.append({
            "source": "bloomberg_ingestion",
            "raw_value": None,
            "converted_value": None,
            "proxy_note": f"File read failed: {raw['error']}",
            "warning": raw["error"],
        })
        return {"extracted": {}, "audit_log": audit_log}

    cells = raw["cells"]
    sheets = raw["sheets"]

    # Build the compact cell dump
    lines = [f"{c['sheet']}!{c['cell']}: {c['value']}" for c in cells]
    contents = "\n".join(lines)

    prompt = _PROMPT_TEMPLATE.format(
        schema=_SCHEMA_DESCRIPTION.strip(),
        n_cells=len(cells),
        n_sheets=len(sheets),
        contents=contents,
    )

    # LLM call
    try:
        from langchain_core.messages import HumanMessage
        llm = get_llm(temperature=0.0)
        response = llm.invoke([HumanMessage(content=prompt)])
        raw_text = response.content if hasattr(response, "content") else str(response)
    except Exception as e:
        err = f"LLM call failed: {e}"
        audit_log.append({
            "source": "bloomberg_ingestion",
            "raw_value": None,
            "converted_value": None,
            "proxy_note": err,
            "warning": err,
        })
        return {"extracted": {}, "audit_log": audit_log, "llm_error": err}

    # Parse JSON defensively — strip markdown fences if present
    json_text = _strip_fences(raw_text)
    try:
        extracted = json.loads(json_text)
    except json.JSONDecodeError as e:
        err = f"JSON parse failed: {e}. Raw response (first 400 chars): {raw_text[:400]!r}"
        audit_log.append({
            "source": "bloomberg_ingestion",
            "raw_value": raw_text[:200],
            "converted_value": None,
            "proxy_note": "Malformed JSON from LLM — known failure mode for local models",
            "warning": err,
        })
        return {"extracted": {}, "audit_log": audit_log, "llm_error": err}

    if not isinstance(extracted, dict):
        err = f"LLM returned {type(extracted).__name__} instead of a dict"
        audit_log.append({
            "source": "bloomberg_ingestion",
            "raw_value": raw_text[:200],
            "converted_value": None,
            "proxy_note": err,
            "warning": err,
        })
        return {"extracted": {}, "audit_log": audit_log, "llm_error": err}

    # Build per-value audit entries from the extracted schema
    audit_log.extend(_build_audit_entries(extracted, cells))

    return {"extracted": extracted, "audit_log": audit_log}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _strip_fences(text: str) -> str:
    """Remove markdown code fences if the LLM added them despite instructions."""
    text = text.strip()
    # ```json ... ``` or ``` ... ```
    match = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if match:
        return match.group(1).strip()
    # Single backtick wrapping
    if text.startswith("`") and text.endswith("`"):
        return text[1:-1].strip()
    return text


def _build_audit_entries(extracted: dict, cells: list[dict]) -> list[dict]:
    """Walk the extracted schema and emit one audit entry per leaf value."""
    entries: list[dict] = []

    # Build a lookup from "Sheet!Cell" -> original string value for traceability
    cell_lookup: dict[str, str] = {
        f"{c['sheet']}!{c['cell']}": c["value"] for c in cells
    }

    def _emit(instrument_type: str, field_path: str,
              value: object, sheet: str, cell: str) -> None:
        ref = f"{sheet}!{cell}" if sheet and cell else "unknown"
        raw = cell_lookup.get(ref, str(value))
        entries.append({
            "source": "bloomberg_ingestion",
            "instrument_type": instrument_type,
            "field": field_path,
            "source_sheet": sheet,
            "source_cell": cell,
            "raw_value": raw,
            "converted_value": value,
            "proxy_note": f"Extracted by LLM from {ref}",
        })

    for itype, data in extracted.items():
        if not isinstance(data, dict):
            continue
        # Emit entries for list-of-point fields
        for list_field in ("points", "forward_points", "domestic_curve",
                           "foreign_curve", "vol_surface", "spread_curve"):
            points = data.get(list_field, [])
            if not isinstance(points, list):
                continue
            for pt in points:
                if not isinstance(pt, dict):
                    continue
                sheet = pt.get("source_sheet", "")
                cell = pt.get("source_cell", "")
                for k, v in pt.items():
                    if k in ("source_sheet", "source_cell"):
                        continue
                    _emit(itype, f"{list_field}.{k}", v, sheet, cell)
        # Emit scalar fields (spot, currency, etc.)
        for scalar_field in ("spot", "currency", "as_of", "pair", "ticker",
                             "seniority", "reference_entity", "recovery_rate_pct",
                             "dividend_yield_pct", "points_in_pips"):
            if scalar_field in data:
                src = data.get("spot_source", {}) if scalar_field == "spot" else {}
                sheet = src.get("sheet", "") if isinstance(src, dict) else ""
                cell_ = src.get("cell", "") if isinstance(src, dict) else ""
                _emit(itype, scalar_field, data[scalar_field], sheet, cell_)

    return entries
