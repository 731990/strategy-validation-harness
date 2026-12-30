"""Point-in-time technical indicators for bar-level simulation.

All functions are pure: they read a slice of historical bars ending AT the
decision bar and never look forward.  Every indicator here was parity-tested
against a live trading system's harness before extraction (see
docs/case-study.md); the semantics below are the ones that survived
contact with real money (paper) measurement.

Conventions
-----------
* A bar ("kline row") is a tuple ``(open_ms, open, high, low, close,
  quote_volume)`` — the minimal OHLCV+volume set a strategy needs.
* RSI and ATR use Wilder smoothing (the classic definition), not the
  simple-average variant.  The distinction matters: simple-average RSI
  reacts faster and produces different signal counts on the same data.
* All functions return ``None`` when there is insufficient history —
  callers must treat ``None`` as "no decision possible", never as a
  neutral value.
"""
from __future__ import annotations

from typing import Sequence

KlineRow = tuple  # (open_ms: int, open: float, high: float, low: float,
#                 close: float, quote_volume: float)


def rsi_wilder(closes: Sequence[float], period: int = 14) -> float | None:
    """Wilder-smoothed RSI over ``closes`` (oldest first).

    Requires at least ``period + 1`` closes.  The first average gain/loss
    is the simple mean of the first ``period`` changes; subsequent values
    use the Wilder recursion ``avg = (avg * (period - 1) + change) /
    period``.

    Degenerate cases (documented, deliberate):
      * no gains and no losses  -> 50.0 (neutral)
      * no losses               -> 100.0
    """
    if len(closes) < period + 1:
        return None
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    avg_g, avg_l = gains / period, losses / period
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (period - 1) + max(d, 0.0)) / period
        avg_l = (avg_l * (period - 1) + max(-d, 0.0)) / period
    if avg_g == 0.0 and avg_l == 0.0:
        return 50.0
    if avg_l == 0.0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + avg_g / avg_l)


def atr_pct_wilder(rows: Sequence[KlineRow], i: int,
                   period: int = 14) -> float | None:
    """Wilder ATR at bar ``i`` as a FRACTION of that bar's close.

    True range uses the full high/low/prev-close definition.  Requires
    ``i >= period`` (the previous ``period`` bars must exist for the
    true-range series).
    """
    if i < period:
        return None
    trs = []
    for j in range(i - period + 1, i + 1):
        pc = rows[j - 1][4]
        trs.append(max(rows[j][2] - rows[j][3],
                       abs(rows[j][2] - pc), abs(rows[j][3] - pc)))
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr / rows[i][4]
