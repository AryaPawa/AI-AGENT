"""Metric helpers for comparing single-agent vs multi-agent runs."""

from __future__ import annotations


def compare_npvs(single_results: dict, multi_results: dict, tolerance: float = 0.01) -> dict:
    """Compare NPVs between two pricing result dicts.

    Args:
        single_results: pricing_results from single-agent run {id: {npv: ...}}.
        multi_results: pricing_results from multi-agent run {id: {npv: ...}}.
        tolerance: Maximum allowed absolute difference (default 0.01 = 1 cent).

    Returns:
        dict with 'match' (bool), 'differences' list, and per-instrument comparison.
    """
    differences = []
    per_instrument = {}
    all_ids = set(single_results) | set(multi_results)

    for iid in sorted(all_ids):
        s = single_results.get(iid, {}).get("npv")
        m = multi_results.get(iid, {}).get("npv")
        if s is None or m is None:
            differences.append(f"{iid}: missing in {'single' if s is None else 'multi'} results")
            per_instrument[iid] = {"single_npv": s, "multi_npv": m, "match": False}
        else:
            diff = abs(s - m)
            match = diff <= tolerance
            per_instrument[iid] = {"single_npv": s, "multi_npv": m, "diff": diff, "match": match}
            if not match:
                differences.append(f"{iid}: single={s:.2f}, multi={m:.2f}, diff={diff:.4f}")

    return {
        "match": len(differences) == 0,
        "differences": differences,
        "per_instrument": per_instrument,
    }


def summarise_tokens(token_usage: dict) -> dict:
    """Extract total token counts from a token_usage dict."""
    return {
        "total_prompt": token_usage.get("total_prompt", 0),
        "total_completion": token_usage.get("total_completion", 0),
        "total": token_usage.get("total_prompt", 0) + token_usage.get("total_completion", 0),
        "by_agent": token_usage.get("by_agent", {}),
    }
