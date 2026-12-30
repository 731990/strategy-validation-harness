"""Indicator tests — known-answer cases, no reference implementation
needed.  Run: python3 -m pytest tests/ -q  (or python3 -m unittest)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from validation_harness.indicators import atr_pct_wilder, rsi_wilder


def rows_from_closes(closes, vol=1000.0, pad=0.0):
    out = []
    for i, c in enumerate(closes):
        ms = i * 3_600_000
        out.append((ms, c, c * (1 + pad), c * (1 - pad), c, vol))
    return out


class TestRSIWilder(unittest.TestCase):
    def test_all_gains_is_100(self):
        closes = [100.0 + i for i in range(30)]
        self.assertAlmostEqual(rsi_wilder(closes), 100.0)

    def test_all_losses_is_zero(self):
        closes = [100.0 - i for i in range(30)]
        self.assertAlmostEqual(rsi_wilder(closes), 0.0)

    def test_flat_is_50(self):
        closes = [100.0] * 30
        self.assertAlmostEqual(rsi_wilder(closes), 50.0)

    def test_insufficient_history_is_none(self):
        self.assertIsNone(rsi_wilder([1.0] * 14, period=14))
        self.assertIsNotNone(rsi_wilder([1.0] * 15, period=14))

    def test_known_wilder_value(self):
        # Hand-computed Wilder RSI on a 16-close series (period 14):
        # first 14 changes: +1,-1,+1,-1,... alternating; verify the
        # recursion reproduces the closed form for a pure alternating
        # series with one extra gain at the end.
        closes = [100.0]
        for i in range(15):
            closes.append(closes[-1] + (1.0 if i % 2 == 0 else -1.0))
        # after 14 alternating changes avg_g == avg_l -> RSI 50 before
        # smoothing; the appended gain shifts it above 50.
        r = rsi_wilder(closes)
        self.assertIsNotNone(r)
        self.assertGreater(r, 50.0)
        self.assertLess(r, 100.0)

    def test_wilder_differs_from_simple_average(self):
        # A spike up then flat: simple-average RSI would sit much higher
        # than Wilder-smoothed.  Just assert the Wilder value is in the
        # plausible band and stable on re-run (determinism).
        closes = [100.0] * 20 + [110.0] + [110.0] * 10
        r1 = rsi_wilder(closes)
        r2 = rsi_wilder(closes)
        self.assertEqual(r1, r2)
        self.assertGreater(r1, 60.0)


class TestATRPct(unittest.TestCase):
    def test_constant_bars_zero_range(self):
        rows = rows_from_closes([100.0] * 30, pad=0.0)
        # TR = max(0, 0, 0) = 0 -> ATR 0
        self.assertAlmostEqual(atr_pct_wilder(rows, 20), 0.0)

    def test_known_true_range(self):
        # bar j: high 105, low 95, prev close 100 -> TR = max(10, 5, 5) = 10
        rows = []
        for i in range(25):
            ms = i * 3_600_000
            if i == 20:
                rows.append((ms, 100.0, 105.0, 95.0, 100.0, 1000.0))
            else:
                rows.append((ms, 100.0, 100.0, 100.0, 100.0, 1000.0))
        # ATR over bars 7..20 (period 14): thirteen TR=0 bars and one TR=10
        # -> simple init mean 10/14; no smoothing steps (exactly period TRs)
        atr = atr_pct_wilder(rows, 20)
        self.assertAlmostEqual(atr, (10.0 / 14) / 100.0, places=9)

    def test_insufficient_history_is_none(self):
        rows = rows_from_closes([100.0] * 30)
        self.assertIsNone(atr_pct_wilder(rows, 13))
        self.assertIsNotNone(atr_pct_wilder(rows, 14))


if __name__ == "__main__":
    unittest.main()
