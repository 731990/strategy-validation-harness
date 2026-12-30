"""Cost-model tests: fail-open behavior and arithmetic."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from validation_harness.costs import (build_cost_vector, load_cost_vector,
                                      measured_rt_cost_pct,
                                      per_side_slippage_pct)

GOOD_DOC = {
    "version": 1,
    "fee_per_side_pct": 0.00019,  # decimal fraction (0.019%)
    "symbols": {
        "BTCUSD": {"buy_med_bps": 0.2, "sell_med_bps": 0.1,
                   "rt_med_bps": 0.3, "n": 100},
        "THINUSD": {"buy_med_bps": 50.0, "sell_med_bps": 60.0,
                    "rt_med_bps": 110.0, "n": 100},
    },
}


class TestLoadCostVector(unittest.TestCase):
    def _write(self, obj: str) -> str:
        fd, path = tempfile.mkstemp(suffix=".json")
        with open(fd, "w") as f:
            f.write(obj)
        return path

    def test_valid_doc(self):
        p = self._write(json.dumps(GOOD_DOC))
        doc = load_cost_vector(p)
        self.assertEqual(doc["symbols"]["BTCUSD"]["rt_med_bps"], 0.3)

    def test_missing_file_fail_open(self):
        self.assertEqual(load_cost_vector("/nonexistent/costs.json"), {})

    def test_corrupt_json_fail_open(self):
        p = self._write("{not json")
        self.assertEqual(load_cost_vector(p), {})

    def test_wrong_version_fail_open(self):
        bad = dict(GOOD_DOC, version=2)
        p = self._write(json.dumps(bad))
        self.assertEqual(load_cost_vector(p), {})

    def test_wrong_shape_fail_open(self):
        p = self._write(json.dumps({"version": 1, "symbols": "nope"}))
        self.assertEqual(load_cost_vector(p), {})


class TestCostMath(unittest.TestCase):
    def test_rt_cost_sweep_plus_fees(self):
        # 0.3 bps sweep + 2 * 0.019% fees = 0.003% + 0.038% = 0.041%
        c = measured_rt_cost_pct("BTCUSD", GOOD_DOC)
        self.assertAlmostEqual(c, 0.041, places=6)

    def test_thin_symbol_cost(self):
        # 110 bps + 0.038% = 1.138%
        c = measured_rt_cost_pct("THINUSD", GOOD_DOC)
        self.assertAlmostEqual(c, 1.138, places=6)

    def test_unmeasured_is_none(self):
        self.assertIsNone(measured_rt_cost_pct("NOPE", GOOD_DOC))

    def test_explicit_fee_override(self):
        # fee_rt_pct is a decimal fraction: 0.005 = 0.5% round trip
        c = measured_rt_cost_pct("BTCUSD", GOOD_DOC, fee_rt_pct=0.005)
        self.assertAlmostEqual(c, 0.003 + 0.5, places=6)

    def test_per_side_slippage(self):
        b, s = per_side_slippage_pct("BTCUSD", GOOD_DOC)
        self.assertAlmostEqual(b, 0.00002, places=9)
        self.assertAlmostEqual(s, 0.00001, places=9)

    def test_per_side_unmeasured_is_none(self):
        self.assertIsNone(per_side_slippage_pct("NOPE", GOOD_DOC))

    def test_build_roundtrip(self):
        doc = build_cost_vector({"btcusd": {"rt_med_bps": 0.3, "n": 5}},
                                fee_per_side_pct=0.0002)
        self.assertEqual(doc["version"], 1)
        self.assertIn("BTCUSD", doc["symbols"])  # upper-cased
        self.assertAlmostEqual(
            measured_rt_cost_pct("BTCUSD", doc), 0.003 + 0.04, places=6)


if __name__ == "__main__":
    unittest.main()
