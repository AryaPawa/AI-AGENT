"""Generate an EY-style IPV validation report as a .docx file.

Produces: header block, per-instrument trade-details tables,
per-risk-measure comparison tables (one table per measure across all
instruments; EY Value populated, Bank Value / diff columns left blank),
and a filtered methodology appendix.

Conventions followed:
- Returns gracefully on missing data (blank cell / skipped section), never raises.
- No LLM calls, no pricing_lib modifications.
- All instrument field names taken from io_handlers/excel_reader.py and
  pricing_lib shapes as they exist in the codebase.
"""

from __future__ import annotations

import datetime
from typing import Any

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


# ---------------------------------------------------------------------------
# Colour palette (matches navy used in the PDF report)
# ---------------------------------------------------------------------------
_NAVY = RGBColor(0x1F, 0x38, 0x64)
_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
_LIGHT_BLUE = RGBColor(0xDC, 0xE6, 0xF1)
_ORANGE = RGBColor(0xC0, 0x50, 0x00)   # placeholder warning colour


# ---------------------------------------------------------------------------
# Placeholder sentinel
# Values returned by extractor functions that are computed approximations
# (not sourced from real instrument data) are wrapped in _Placeholder so
# the table builder can render them distinctively.
# ---------------------------------------------------------------------------

class _Placeholder:
    """Wraps a display string that is an approximation, not a real data field."""
    def __init__(self, text: str) -> None:
        self.text = text


# ---------------------------------------------------------------------------
# Trade-details column schema
# Each entry: (column_header, callable(instrument_dict) -> str | _Placeholder)
# ---------------------------------------------------------------------------

def _fmt_notional(inst: dict) -> str:
    v = inst.get("notional")
    return f"{v:,.0f}" if isinstance(v, (int, float)) else ""


def _fmt_rate(inst: dict) -> str:
    v = inst.get("fixed_rate")
    return f"{v:.4%}" if isinstance(v, (int, float)) else ""


def _fmt_tenor(inst: dict) -> str:
    v = inst.get("tenor_years")
    return f"{v:.1f}Y" if isinstance(v, (int, float)) else ""


def _fmt_position(inst: dict) -> str:
    return "Pay Fixed" if inst.get("pay_fixed", True) else "Receive Fixed"


def _fmt_maturity(inst: dict) -> _Placeholder:
    """Approximate maturity year from tenor — real maturity date not in state.
    Returned as _Placeholder so the table builder renders it distinctively."""
    v = inst.get("tenor_years")
    if not isinstance(v, (int, float)):
        return _Placeholder("MATURITY UNKNOWN")
    year = datetime.date.today().year + int(v)
    return _Placeholder(f"~{year} (APPROX.)")


def _fmt_fixed_freq(inst: dict) -> str:
    v = inst.get("fixed_frequency")
    return f"{v}× / year" if v is not None else ""


def _fmt_float_freq(inst: dict) -> str:
    v = inst.get("floating_frequency")
    return f"{v}× / year" if v is not None else ""


# Schema lookup: instrument_type (uppercase) -> list of (header, extractor)
_TRADE_TABLE_SCHEMA: dict[str, list[tuple[str, Any]]] = {
    "IRS": [
        ("Deal ID",             lambda i: i.get("id", "")),
        ("Notional",            _fmt_notional),
        ("Fixed Rate",          _fmt_rate),
        ("Tenor",               _fmt_tenor),
        ("Position",            _fmt_position),
        ("Fixed Freq.",         _fmt_fixed_freq),
        ("Floating Freq.",      _fmt_float_freq),
        ("Approx. Maturity Yr", _fmt_maturity),
    ],
    "FX_VANILLA_OPTION": [
        ("Deal ID",       lambda i: i.get("id", "")),
        ("Pair",          lambda i: i.get("pair", "")),
        ("C/P",           lambda i: i.get("call_put", "")),
        ("Strike",        lambda i: str(i.get("strike", ""))),
        ("Spot",          lambda i: str(i.get("spot", ""))),
        ("Forward",       lambda i: str(i.get("forward", ""))),
        ("Domestic DF",   lambda i: str(i.get("domestic_df", ""))),
        ("Maturity",      lambda i: str(i.get("maturity", ""))),
    ],
    "FX_AVERAGE_STRIKE_OPTION": [
        ("Deal ID",      lambda i: i.get("id", "")),
        ("Pair",         lambda i: i.get("pair", "")),
        ("Type",         lambda i: i.get("option_type", "")),
        ("Maturity",     lambda i: str(i.get("maturity", ""))),
        ("Spot",         lambda i: str(i.get("spot", ""))),
        ("Past Avg",     lambda i: str(i.get("past_avg", ""))),
        ("Notional USD", lambda i: str(i.get("notional", ""))),
        ("MTM (INR)",    lambda i: str(i.get("mtm_inr", ""))),
    ],
}

# Risk measures keyed by instrument type (uppercase).
# Each entry: (display_label, key_in_pricing_results_or_greeks, source)
# source is "pricing_results" or "greeks".
_RISK_MEASURES: dict[str, list[tuple[str, str, str]]] = {
    "IRS": [
        ("NPV",  "npv",  "pricing_results"),
        ("DV01", "dv01", "greeks"),
    ],
}


# ---------------------------------------------------------------------------
# Appendix text — verbatim from the EY sample document
# ---------------------------------------------------------------------------

_APPENDIX_SECTIONS: list[dict] = [
    {
        "number": "A.1",
        "title": "European FX Options",
        "applies_to": {"FX_VANILLA_OPTION"},
        "body": (
            "A currency option is a transaction whereby the buyer pays a premium to the seller "
            "for the right, but not the obligation, to buy or sell a specified quantity of "
            "currency on or before a fixed date (the maturity or expiration) at a prefixed "
            "exchange rate (the strike). In a European option the right may be exercised only "
            "at maturity.\n\n"
            "The value of a European currency option is calculated assuming the currency pair's "
            "spot rate follows a log-normal process, using the Garman-Kohlhagen model. The model "
            "incorporates two interest rates — one for each currency. Where r_d is the domestic "
            "risk-free rate to expiry and r_f is the foreign risk-free rate (the domestic currency "
            "being the currency in which the option value is obtained), and FX rates — both strike "
            "and spot — are quoted in units of domestic currency per unit of foreign currency, the "
            "domestic-currency value of a European call on the foreign currency is:\n\n"
            "    c = S₀ · DF₁ · N(d₁) − K · DF₂ · N(d₂)\n\n"
            "and the corresponding European put value is:\n\n"
            "    p = −S₀ · DF₁ · N(−d₁) + K · DF₂ · N(−d₂)\n\n"
            "where d₁ = [ ln( (S₀/K) · (DF₁/DF₂) ) + ½ · σ² · T_e ] "
            "/ ( σ · √T_e ), and d₂ = d₁ − σ · √T_e. "
            "Here S₀ is the current spot rate, K the strike, N(·) the cumulative normal "
            "distribution function, DF₁ the discount factor of the base currency, DF₂ the "
            "discount factor of the non-base currency, T_d the delivery date after exercise, T_e "
            "the exercise due date, and σ the volatility of the spot at expiry."
        ),
    },
    {
        "number": "A.2",
        "title": "Volatility Surface and Vanna-Volga Smile",
        "applies_to": {"FX_VANILLA_OPTION", "FX_AVERAGE_STRIKE_OPTION"},
        "body": (
            "A single volatility number is insufficient because market participants price "
            "in-the-money, at-the-money, and out-of-the-money options differently. The base "
            "at-the-money volatility quotes for standard tenors are sourced from Bloomberg. "
            "To value options that are not exactly at-the-money, a volatility surface is "
            "constructed incorporating market quotes for Risk Reversals (measuring the market’s "
            "preference for calls versus puts) and Butterfly / Strangle spreads (measuring the "
            "market’s perception of extreme moves) at the 10-delta and 25-delta points, to arrive "
            "at the correct volatility for the specific strike of the option.\n\n"
            "The smile correction is applied using a 4-point Castagna-Mercurio minimum-norm "
            "Vanna-Volga method. The four node volatilities are derived from the ATM volatility "
            "together with the Risk Reversal (RR) and Butterfly (BF) quotes at the 25-delta and "
            "10-delta points, using the market conventions σ(25ΔC) = σ_ATM + BF₂₅ "
            "+ RR₂₅/2, σ(25ΔP) = σ_ATM + BF₂₅ − RR₂₅/2, "
            "and the analogous relations at the 10-delta wing. Each node volatility is converted "
            "into a node strike from the spot-delta convention, "
            "Kᴵ = F · exp(∓ N⁻¹(Δᴵ) · σᴵ · "
            "√T_e + ½σᴵ²T_e), where F is the forward and N⁻¹ "
            "the inverse normal.\n\n"
            "The correction itself is the difference between pricing the four representative "
            "options at their own node volatilities and pricing them at the flat ATM volatility "
            "— in other words, the incremental premium that the observed smile adds at each "
            "wing (the “volatility cost”). To map these four wing-level costs onto the "
            "specific strike being valued, a 3×4 matrix A of the smile-sensitive risk measures "
            "(Vega, Vanna, Volga) is built at the four node strikes, all evaluated at the ATM "
            "volatility, and a target vector b of the same three measures is built at the option’s "
            "own strike. The minimum-norm weights are obtained by solving w = Aᵀ(A·Aᵀ)"
            "⁻¹b; intuitively, these weights blend the four wing corrections so that the "
            "resulting adjustment reproduces the option’s Vega, Vanna and Volga exposure. The "
            "Vanna-Volga-adjusted price is then the Black-Scholes price at the ATM volatility plus "
            "the weighted sum of the four volatility-cost terms, "
            "VV price = BS(K, σ_ATM) + Σᴵ wᴵ · [BS(Kᴵ, σᴵ) "
            "− BS(Kᴵ, σ_ATM)]. For a put, the value is recovered from the "
            "corresponding call by put-call parity."
        ),
    },
    {
        "number": "A.3",
        "title": "Average Strike Option (ASO)",
        "applies_to": {"FX_AVERAGE_STRIKE_OPTION"},
        "body": (
            "The Average Strike Option is valued using the Geometric Brownian Averaging "
            "closed-form approach within a Margrabe spread-option framework, with a blended "
            "drift correction. The expected average is constructed from the accrued past fixings "
            "and the forward-implied future fixings. The same observable Bloomberg inputs used "
            "in the FX options methodology are used for the ASO, and the Vanna-Volga smile "
            "adjustment is applied consistently with the target strike taken as the expected "
            "average. Greeks are computed by central finite differences. Since all inputs used "
            "for the valuation are observable and taken directly from Bloomberg, the valuation "
            "fits within the Level 2 fair-value hierarchy as defined by the applicable RBI "
            "guidance."
        ),
    },
    {
        "number": "A.4",
        "title": "Risk Sensitivities and Bump Conventions",
        "applies_to": {"FX_VANILLA_OPTION", "FX_AVERAGE_STRIKE_OPTION"},
        "body": (
            "All sensitivities are computed by central finite differences (a symmetric up-bump "
            "and down-bump around the base case), with the explicit bump sizes set out below.\n\n"
            "Delta and Gamma — spot bump of ±1% of spot (ΔS = 0.01 · S), "
            "applied as a full Vanna-Volga re-price.\n\n"
            "Vega and Volga — volatility bump of ±0.1 volatility point "
            "(Δσ = 0.1%), applied to the ATM volatility.\n\n"
            "Theta — pure time-value decay over one business day. The valuation date is "
            "rolled forward one business day while the market data is held constant.\n\n"
            "BPV1 and BPV2 — sensitivity to a 1-basis-point (0.01%) parallel shift in the "
            "base-currency (USD OIS) and non-base-currency (INR cross-currency) discount curves "
            "respectively."
        ),
    },
]

_IRS_APPENDIX_PLACEHOLDER = (
    "[DRAFT — PENDING SIGN-OFF] Interest Rate Swap valuation follows a single-curve OIS "
    "discounting framework. The fixed leg is valued as the present value of contractual "
    "coupon cash flows discounted at the bootstrapped par-swap curve. The floating leg "
    "is valued via the par-bond identity: notional × (1 − DF(T_n)). Greeks are "
    "computed by bump-and-reprice: DV01 via a 1bp parallel shift of all par rates; key "
    "rate durations via individual 1bp pillar bumps followed by full re-bootstrapping. "
    "This section is a draft placeholder and has not been reviewed against any EY "
    "methodology document."
)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def generate_ipv_report(
    output_path: str,
    instruments: list[dict],
    pricing_results: dict,
    greeks: dict,
    counterparty: str = "—",
    valuation_date: str | None = None,
    prepared_by: str = "EY",
) -> str:
    """Build an EY-style IPV validation .docx report.

    Args:
        output_path: Destination .docx path.
        instruments: List of instrument dicts from PricingState["instruments"].
        pricing_results: PricingState["pricing_results"] — {instrument_id: {npv, ...}}.
        greeks: PricingState["greeks"] — {instrument_id: {dv01, ...}}.
        counterparty: Counterparty name. If "—" (the default), rendered as a
                      bold all-caps placeholder in the docx.
        valuation_date: ISO date string from state (market_data["curve_date"]).
                        If None, falls back to today and is rendered as a placeholder.
        prepared_by: Preparer name for the header.

    Returns:
        output_path on success.  Never raises — writes whatever completed.
    """
    vdate_is_real = valuation_date is not None
    if valuation_date is None:
        valuation_date = datetime.date.today().isoformat()

    doc = Document()
    _set_margins(doc)

    _build_header(doc, counterparty, valuation_date, prepared_by,
                  counterparty_is_placeholder=(counterparty == "—"),
                  date_is_placeholder=not vdate_is_real)

    instrument_types_present: set[str] = {
        i.get("type", "").upper() for i in instruments
    }

    # ── Trade-details tables (one per instrument type) ──────────────────────
    by_type: dict[str, list[dict]] = {}
    for inst in instruments:
        itype = inst.get("type", "UNKNOWN").upper()
        by_type.setdefault(itype, []).append(inst)

    table_counter = 0
    for itype, group in by_type.items():
        table_counter += 1
        _build_trade_details_table(doc, group, itype, table_counter)
        doc.add_paragraph()

    # ── Comparison tables (one per risk measure, all instruments as rows) ───
    # Collect ordered unique measures across all types present, preserving
    # the order they appear in _RISK_MEASURES for each type.
    seen_labels: set[str] = set()
    ordered_measures: list[tuple[str, str, str]] = []  # (label, field, source)
    for itype in sorted(instrument_types_present):      # stable order
        for label, field, source in _RISK_MEASURES.get(itype, []):
            if label not in seen_labels:
                seen_labels.add(label)
                ordered_measures.append((label, field, source))

    for label, field, source in ordered_measures:
        # Gather all instruments that carry this measure
        rows: list[tuple[str, str, object]] = []  # (deal_id, identifier, ey_value)
        for inst in instruments:
            itype = inst.get("type", "UNKNOWN").upper()
            if not any(m[0] == label for m in _RISK_MEASURES.get(itype, [])):
                continue
            iid = inst.get("id", "")
            pr = pricing_results.get(iid, {})
            gk = greeks.get(iid, {})
            raw_value = pr.get(field) if source == "pricing_results" else gk.get(field)
            rows.append((iid, _instrument_identifier(inst), raw_value))

        if rows:
            table_counter += 1
            _build_comparison_table(doc, label, rows, table_counter)
            doc.add_paragraph()

    # ── Appendix ────────────────────────────────────────────────────────────
    _build_appendix(doc, instrument_types_present)

    try:
        import os
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        doc.save(output_path)
    except Exception:
        pass

    return output_path


# ---------------------------------------------------------------------------
# Section builders
# ---------------------------------------------------------------------------

def _build_header(
    doc: Document,
    counterparty: str,
    valuation_date: str,
    prepared_by: str,
    counterparty_is_placeholder: bool,
    date_is_placeholder: bool,
) -> None:
    # Top line: bold, left-aligned brand separator
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = p.add_run("EY  |  ")
    run.bold = True
    run.font.size = Pt(13)
    run.font.color.rgb = _NAVY
    if counterparty_is_placeholder:
        run2 = p.add_run("[COUNTERPARTY NOT SET]")
        run2.bold = True
        run2.font.size = Pt(13)
        run2.font.color.rgb = _ORANGE
        run3 = p.add_run(" IPV — Curve & MTM Validation Report")
        run3.bold = True
        run3.font.size = Pt(13)
        run3.font.color.rgb = _NAVY
    else:
        run.text = f"EY  |  {counterparty} IPV — Curve & MTM Validation Report"

    doc.add_paragraph()

    # Title line: bold, centered, larger
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run("Independent Price Verification (IPV) Report")
    run.bold = True
    run.font.size = Pt(16)
    run.font.color.rgb = _NAVY

    # Subtitle: bold, centered
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run("Curve and MTM Validation — Structured FX Derivatives")
    run.bold = True
    run.font.size = Pt(12)
    run.font.color.rgb = _NAVY

    # Info line: italic, centered, smaller — counterparty and date may be placeholders
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.add_run("Counterparty: ").italic = True   # set below — need the run object
    # Rebuild properly
    p.clear()

    # Re-add as a paragraph with mixed runs
    p = doc.paragraphs[-1]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER

    def _info_run(text: str, is_placeholder: bool) -> None:
        r = p.add_run(text.upper() if is_placeholder else text)
        r.italic = True
        r.bold = is_placeholder
        r.font.size = Pt(9)
        if is_placeholder:
            r.font.color.rgb = _ORANGE

    p.add_run("Counterparty: ").font.size = Pt(9)
    _info_run(
        "[COUNTERPARTY NOT SET]" if counterparty_is_placeholder else counterparty,
        counterparty_is_placeholder,
    )
    p.add_run("   |   Valuation Date: ").font.size = Pt(9)
    _info_run(
        f"[FALLBACK DATE — {valuation_date}]" if date_is_placeholder else valuation_date,
        date_is_placeholder,
    )
    p.add_run(f"   |   Prepared by: {prepared_by}").font.size = Pt(9)

    doc.add_paragraph()


def _build_trade_details_table(
    doc: Document,
    instruments: list[dict],
    itype: str,
    table_num: int,
) -> None:
    schema = _TRADE_TABLE_SCHEMA.get(itype)

    # Caption
    p = doc.add_paragraph()
    run_label = p.add_run(f"Table {table_num}: ")
    run_label.bold = True
    run_label.italic = True
    run_caption = p.add_run(f"Trade details for {_type_display(itype)}")
    run_caption.italic = True

    if schema is None:
        p2 = doc.add_paragraph()
        p2.add_run(
            f"[No trade-table schema defined for instrument type '{itype}'.]"
        ).italic = True
        return

    headers = [col for col, _ in schema]
    extractors = [fn for _, fn in schema]

    tbl = doc.add_table(rows=1 + len(instruments), cols=len(headers))
    tbl.style = "Table Grid"

    # Header row
    hdr_row = tbl.rows[0]
    for col_idx, h in enumerate(headers):
        _write_cell(hdr_row.cells[col_idx], h, bold=True, bg=_NAVY, fg=_WHITE, font_size=9)

    # Data rows
    for row_idx, inst in enumerate(instruments):
        row = tbl.rows[row_idx + 1]
        bg = _LIGHT_BLUE if row_idx % 2 == 1 else None
        for col_idx, fn in enumerate(extractors):
            cell = row.cells[col_idx]
            try:
                result = fn(inst)
            except Exception:
                result = ""
            if isinstance(result, _Placeholder):
                _write_cell(cell, result.text, bold=True, fg=_ORANGE,
                            font_size=9, bg=bg, is_placeholder=True)
            else:
                _write_cell(cell, result, font_size=9, bg=bg)


def _build_comparison_table(
    doc: Document,
    measure_label: str,
    rows: list[tuple[str, str, object]],
    table_num: int,
) -> None:
    """One table for one risk measure, with every applicable instrument as a row.

    Args:
        measure_label: Display name for the risk measure (e.g. "NPV", "DV01").
        rows: List of (deal_id, identifier_str, ey_value) tuples.
        table_num: Running table counter for the caption.
    """
    # Caption
    p = doc.add_paragraph()
    run_label = p.add_run(f"Table {table_num}: ")
    run_label.bold = True
    run_label.italic = True
    run_caption = p.add_run(f"{measure_label} comparison — all instruments")
    run_caption.italic = True

    col_headers = [
        "Deal ID", "Identifier", "EY Value",
        "Bank Value", "Abs Diff", "% of Notional", "Status",
    ]
    tbl = doc.add_table(rows=1 + len(rows), cols=len(col_headers))
    tbl.style = "Table Grid"

    # Header row
    hdr_row = tbl.rows[0]
    for col_idx, h in enumerate(col_headers):
        _write_cell(hdr_row.cells[col_idx], h, bold=True, bg=_NAVY, fg=_WHITE, font_size=9)

    # One data row per instrument
    for row_idx, (deal_id, identifier, ey_value) in enumerate(rows):
        data_row = tbl.rows[row_idx + 1]
        bg = _LIGHT_BLUE if row_idx % 2 == 1 else None
        _write_cell(data_row.cells[0], deal_id, font_size=9, bg=bg)
        _write_cell(data_row.cells[1], identifier, font_size=9, bg=bg)
        # EY Value: format if numeric
        if isinstance(ey_value, float):
            ey_text = f"{ey_value:,.2f}"
        elif ey_value is not None:
            ey_text = str(ey_value)
        else:
            ey_text = ""
        _write_cell(data_row.cells[2], ey_text, font_size=9, bg=bg)
        # Bank Value, Abs Diff, % of Notional, Status — genuinely blank
        for col_idx in range(3, 7):
            _write_cell(data_row.cells[col_idx], "", font_size=9, bg=bg)


def _build_appendix(doc: Document, instrument_types_present: set[str]) -> None:
    applicable = [
        sec for sec in _APPENDIX_SECTIONS
        if sec["applies_to"] & instrument_types_present
    ]
    has_irs = "IRS" in instrument_types_present

    if not applicable and not has_irs:
        return

    doc.add_page_break()
    p = doc.add_paragraph()
    run = p.add_run("Appendix — Methodology")
    run.bold = True
    run.font.size = Pt(14)
    run.font.color.rgb = _NAVY

    for sec in applicable:
        p = doc.add_paragraph()
        run = p.add_run(f"{sec['number']}  {sec['title']}")
        run.bold = True
        run.font.size = Pt(11)
        run.font.color.rgb = _NAVY

        for para_text in sec["body"].split("\n\n"):
            stripped = para_text.strip()
            if stripped:
                doc.add_paragraph(stripped)

        doc.add_paragraph()

    if has_irs:
        p = doc.add_paragraph()
        run = p.add_run("A.IRS  Interest Rate Swap Methodology")
        run.bold = True
        run.font.size = Pt(11)
        run.font.color.rgb = _NAVY
        doc.add_paragraph(_IRS_APPENDIX_PLACEHOLDER)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _instrument_identifier(inst: dict) -> str:
    """Short descriptor for the second column of a comparison table."""
    itype = inst.get("type", "").upper()
    if itype == "IRS":
        tenor = inst.get("tenor_years", "")
        rate = inst.get("fixed_rate")
        pos = "Pay-Fixed" if inst.get("pay_fixed", True) else "Recv-Fixed"
        rate_str = f"{rate:.2%}" if isinstance(rate, float) else ""
        return f"IRS {tenor}Y {rate_str} {pos}".strip()
    if itype in ("FX_VANILLA_OPTION", "FX_AVERAGE_STRIKE_OPTION"):
        return inst.get("pair", itype)
    return itype


def _type_display(itype: str) -> str:
    mapping = {
        "IRS": "Interest Rate Swaps",
        "FX_VANILLA_OPTION": "FX Vanilla Options",
        "FX_AVERAGE_STRIKE_OPTION": "FX Average Strike Options",
    }
    return mapping.get(itype, itype)


def _set_margins(doc: Document) -> None:
    for section in doc.sections:
        section.top_margin = Inches(1.0)
        section.bottom_margin = Inches(1.0)
        section.left_margin = Inches(1.0)
        section.right_margin = Inches(1.0)


def _write_cell(
    cell,
    text: str,
    bold: bool = False,
    bg: RGBColor | None = None,
    fg: RGBColor | None = None,
    font_size: int = 10,
    is_placeholder: bool = False,
) -> None:
    """Write text into a table cell with explicit run-level formatting.

    Uses add_run directly rather than cell.text assignment so that bold,
    colour and size can be applied to the run in a single pass.
    """
    # Apply background shading via XML
    if bg is not None:
        tc = cell._tc
        tcPr = tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        hex_bg = f"{bg[0]:02X}{bg[1]:02X}{bg[2]:02X}"
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:color"), "auto")
        shd.set(qn("w:fill"), hex_bg)
        tcPr.append(shd)

    # Clear any default content and write a single run
    para = cell.paragraphs[0]
    for run in para.runs:
        run.text = ""
    display = text.upper() if is_placeholder else text
    run = para.add_run(display)
    run.bold = bold or is_placeholder
    run.font.size = Pt(font_size)
    if fg is not None:
        run.font.color.rgb = fg
