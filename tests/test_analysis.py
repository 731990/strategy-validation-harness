"""Statistics-module tests, including the power calculation that the
source project used to show its 30-trade window could never prove the
edge it was built to confirm."""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from validation_harness.analysis import (band_report, break_even_cost_pct,
                                         ex_best, format_band_report,
                                         required_sample_size,
                                         shifted_entry_divergence,
                                         sign_test_pvalue, trade_stats)

TRADES = [
    {"net_usd": 1.0, "gross_pct": 1.5, "band_cls": "LIQUID"},
    {"net_usd": -0.5, "gross_pct": 0.0, "band_cls": "LIQUID"},
    {"net_usd": 0.5, "gross_pct": 1.0, "band_cls": "THIN"},
    {"net_usd": -1.0, "gross_pct": -0.5, "band_cls": "THIN"},
]


class TestTradeStats(unittest.TestCase):
    def test_basic(self):
        s = trade_stats([1.0, -1.0, 0.5, -0.5])
        self.assertEqual(s.n, 4)
        self.assertEqual(s.wins, 2)
        self.assertEqual(s.losses, 2)
        self.assertAlmostEqual(s.net, 0.0)
        self.assertAlmostEqual(s.mean, 0.0)
        self.assertAlmostEqual(s.t, 0.0)
        # CI must contain the mean
        self.assertLessEqual(s.ci95_lo, s.mean)
        self.assertGreaterEqual(s.ci95_hi, s.mean)

    def test_empty_is_none(self):
        self.assertIsNone(trade_stats([]))

    def test_single_trade(self):
        s = trade_stats([0.3])
        self.assertEqual(s.n, 1)
        self.assertTrue(math.isnan(s.t))

    def test_significant_positive(self):
        # consistent +0.5 with small spread -> positive t
        s = trade_stats([0.5, 0.4, 0.6, 0.5, 0.45, 0.55, 0.5, 0.4])
        self.assertGreater(s.t, 2.0)
        self.assertGreater(s.ci95_lo, 0.0)


class TestPower(unittest.TestCase):
    def test_source_project_case(self):
        # sd 0.48, edge +0.13/trade -> the source project's ~105-trade
        # requirement (normal approximation lands at ~107; theirs used a
        # slightly different convention — the test pins the order).
        n = required_sample_size(0.13, 0.48)
        self.assertGreater(n, 100)
        self.assertLess(n, 115)

    def test_nonpositive_edge_is_infinite(self):
        self.assertEqual(required_sample_size(0.0, 0.5), float("inf"))
        self.assertEqual(required_sample_size(0.1, 0.0), float("inf"))

    def test_larger_edge_needs_fewer_trades(self):
        self.assertLess(required_sample_size(0.5, 0.48),
                        required_sample_size(0.13, 0.48))


class TestSignTest(unittest.TestCase):
    def test_half_is_one(self):
        self.assertAlmostEqual(sign_test_pvalue(5, 10), 1.0)

    def test_extreme_is_significant(self):
        self.assertLess(sign_test_pvalue(0, 10), 0.01)
        self.assertLess(sign_test_pvalue(10, 10), 0.01)

    def test_empty_is_nan(self):
        self.assertTrue(math.isnan(sign_test_pvalue(0, 0)))


class TestExBest(unittest.TestCase):
    def test_removes_single_max(self):
        nets = [1.0, 5.0, 2.0, -1.0]
        self.assertEqual(ex_best(nets), [1.0, 2.0, -1.0])

    def test_empty(self):
        self.assertEqual(ex_best([]), [])

    def test_ex_best_flips_a_one_trade_wonder(self):
        nets = [6.0] + [-0.5] * 9
        s_full = trade_stats(nets)
        s_ex = trade_stats(ex_best(nets))
        self.assertGreater(s_full.mean, 0)
        self.assertLess(s_ex.mean, 0)


class TestBreakEven(unittest.TestCase):
    def test_mean_gross(self):
        self.assertAlmostEqual(break_even_cost_pct(TRADES),
                               (1.5 + 0.0 + 1.0 - 0.5) / 4.0)

    def test_empty_is_nan(self):
        self.assertTrue(math.isnan(break_even_cost_pct([])))


class TestBandReport(unittest.TestCase):
    def test_segments_and_marks_pooled(self):
        rep = band_report(TRADES)
        self.assertIn("LIQUID", rep)
        self.assertIn("THIN", rep)
        self.assertIn("POOLED_reference_only", rep)
        self.assertEqual(rep["LIQUID"].n, 2)
        self.assertEqual(rep["THIN"].n, 2)
        self.assertEqual(rep["POOLED_reference_only"].n, 4)
        text = format_band_report(rep)
        self.assertIn("REFERENCE ONLY", text)

    def test_empty_band_is_none(self):
        rep = band_report([TRADES[0]])
        self.assertIsNone(rep["THIN"])


class TestShiftedEntryDivergence(unittest.TestCase):
    def test_delta_per_band(self):
        a = [{"net_usd": 1.0, "band_cls": "LIQUID"},
             {"net_usd": -1.0, "band_cls": "THIN"}]
        b = [{"net_usd": 0.5, "band_cls": "LIQUID"},
             {"net_usd": -2.0, "band_cls": "THIN"}]
        rows = shifted_entry_divergence(a, b)
        by_band = {r["band"]: r for r in rows}
        self.assertAlmostEqual(by_band["LIQUID"]["delta"], -0.5)
        self.assertAlmostEqual(by_band["THIN"]["delta"], -1.0)
        self.assertEqual(by_band["LIQUID"]["n_a"], 1)


if __name__ == "__main__":
    unittest.main()
