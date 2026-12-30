"""Measured trading-cost model — the single source of truth for what a
round trip actually costs.

Why this module exists
----------------------
The most common way a backtested strategy turns "profitable" and then loses
real money is a cost model that does not match the venue.  In the source
project this harness was extracted from, THREE contradictory cost claims
coexisted (a preset comment, the paper-fill engine, and the validation
harness), none matching the venue's real fees — and the discrepancy was
large enough to flip a band's verdict from positive to negative.  The fix
was not a better guess: it was MEASUREMENT.

The measurement workflow this module supports:
  1. Sample the live top of book (bid/ask + depth) for the tradeable
     universe over ~a week at varied hours (a scheduler does this; the
     artifact is a JSONL of samples).
  2. Fit per-symbol round-trip cost: the VWAP-vs-mid deviation of a
     realistic order size (the "sweep cost"), plus verified venue fees.
  3. Publish the result as a versioned cost vector (this module's format).
  4. The simulation consumes the vector; unmeasured symbols FAIL OPEN to
     a deliberately conservative flat fallback — never to zero.

Design rules (hard-won, keep them):
  * FAIL-OPEN to the conservative model: a missing/corrupt file or an
    unmeasured symbol must never crash a validation run and must never
    silently default to "free".
  * Slippage and fees stay SEPARATE in the artifact; the combined
    ``rt_med_bps`` is a convenience view for net-P&L math only.
  * Per-symbol costs, not one band average: in the source project the
    per-symbol round-trip costs of the "liquid" band spanned ~130x
    (0.3 bp to 45 bp median), so any single number for the band is
    wrong in both directions for some member.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_COST_VECTOR_FILE = "cost_vector.json"

# Document shape (version 1).  NOTE the fee convention: ``fee_per_side_pct``
# is a DECIMAL FRACTION (0.00019 = 0.019%), matching the source project's
# measured-cost artifact; ``rt_med_bps`` is in basis points.
# {
#   "version": 1,
#   "fee_per_side_pct": 0.00019,        # verified venue taker fee (fraction)
#   "sample_window": {"first_ts": ..., "last_ts": ...},
#   "symbols": {
#     "BTCUSD": {"buy_med_bps": 0.2, "sell_med_bps": 0.1,
#                "rt_med_bps": 0.3, "n": 1836},
#     ...
#   }
# }


def load_cost_vector(path: str | Path | None = None) -> dict[str, Any]:
    """Return the parsed cost-vector document, or ``{}`` on ANY problem
    (missing file, bad JSON, wrong version/shape).  Fail-open: callers use
    their flat conservative fallback when this returns ``{}``."""
    p = Path(path) if path else Path(DEFAULT_COST_VECTOR_FILE)
    if not p.exists():
        return {}
    try:
        doc = json.loads(p.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("cost vector %s unreadable (%s) — flat fallback", p, exc)
        return {}
    if (not isinstance(doc, dict) or doc.get("version") != 1
            or not isinstance(doc.get("symbols"), dict)):
        logger.warning("cost vector %s wrong shape — flat fallback", p)
        return {}
    return doc


def per_side_slippage_pct(sym: str, doc: dict[str, Any]) -> tuple[float, float] | None:
    """``(buy_slip, sell_slip)`` as DECIMAL fractions per side for a market
    order, or ``None`` when the symbol is unmeasured.

    buy = walking the ASK side; sell = walking the BID side.  Suitable for
    fill-model calibration (paper trading), as opposed to the combined
    round-trip figure used for net-P&L math.
    """
    entry = (doc.get("symbols") or {}).get(str(sym).upper())
    if not entry:
        return None
    try:
        buy = float(entry["buy_med_bps"]) / 1e4
        sell = float(entry["sell_med_bps"]) / 1e4
    except (KeyError, TypeError, ValueError):
        return None
    if buy < 0 or sell < 0:
        return None
    return buy, sell


def measured_rt_cost_pct(sym: str, doc: dict[str, Any],
                         fee_rt_pct: float | None = None) -> float | None:
    """Round-trip cost PERCENT (measured sweep deviation + venue fees) for
    one symbol, or ``None`` when unmeasured (caller falls back to flat).

    ``fee_rt_pct`` is a DECIMAL FRACTION (0.0005 = 0.05% round trip) and
    defaults to twice the artifact's verified per-side fee.  The return
    value is in PERCENT.  This is the number the simulation's net-P&L
    math should consume.
    """
    entry = (doc.get("symbols") or {}).get(str(sym).upper())
    if not entry:
        return None
    try:
        rt = float(entry["rt_med_bps"]) / 1e4
    except (KeyError, TypeError, ValueError):
        return None
    if rt < 0:
        return None
    if fee_rt_pct is None:
        fee_rt_pct = 2.0 * float(doc.get("fee_per_side_pct", 0.0))
    return rt * 100.0 + fee_rt_pct * 100.0


def build_cost_vector(symbols: dict[str, dict[str, Any]],
                      fee_per_side_pct: float,
                      sample_window: dict[str, Any] | None = None) -> dict[str, Any]:
    """Assemble a version-1 cost-vector document from per-symbol sample
    stats.  ``symbols`` maps symbol -> {"buy_med_bps", "sell_med_bps",
    "rt_med_bps", "n"} (medians of a sweep-cost fit).  Pure helper — kept
    here so the artifact's producer and consumer cannot drift apart."""
    return {
        "version": 1,
        "fee_per_side_pct": fee_per_side_pct,
        "sample_window": sample_window or {},
        "symbols": {str(s).upper(): dict(v) for s, v in symbols.items()},
    }
