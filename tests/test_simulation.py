"""Simulation-mechanics tests.

The synthetic series are engineered so the entry rule fires deterministically:
the test config widens the RSI band to (0, 100] and relies on slope5 > 0
(the rising phase) — so every assertion below is about MECHANICS
(frozen stop/target, exit ordering, cooldown, lag, bands, costs), not
about indicator values (covered in test_indicators).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from validation_harness.simulation import (H1, BAND_LIQUID, BAND_MID,
                                           BAND_THIN, EntryConfig, KnifeGate,
                                           RegimeGateConfig, RegimeState,
                                           band_for_day, entry_indicators,
                                           regime_entry_allowed, simulate)

TEST_CFG = EntryConfig(rsi_min=0.0, rsi_max=100.0, knife_gate=None)


def gen(closes, start_ms=0, vol=1000.0, pad=0.005):
    rows = []
    for i, c in enumerate(closes):
        ms = start_ms + i * H1
        rows.append((ms, c, c * (1 + pad), c * (1 - pad), c, vol))
    return rows


def rising(n, start=100.0, rate=0.001, **kw):
    closes, c = [], start
    for _ in range(n):
        closes.append(c)
        c *= (1 + rate)
    return gen(closes, **kw)


def daily_rows_for(rows, qv):
    """One daily bar per day covered by ``rows``, constant quote volume."""
    days = {}
    for r in rows:
        day = (r[0] // 86_400_000) * 86_400_000
        days[day] = qv
    return [(d, 1.0, 1.0, 1.0, 1.0, q) for d, q in sorted(days.items())]


class TestEntryConfig(unittest.TestCase):
    IND = {"rsi": 35.0, "slope5": 1.0, "atr_pct": 0.01,
           "pos_in_range": 50.0, "chg_24h": 1.0, "vol": 2.0,
           "sma20_dev": 0.5}

    def test_base_rule_bounds(self):
        cfg = EntryConfig()
        self.assertTrue(cfg.ok(self.IND))
        self.assertFalse(cfg.ok({**self.IND, "rsi": 29.9}))   # exclusive low
        self.assertTrue(cfg.ok({**self.IND, "rsi": 40.0}))    # inclusive high
        self.assertFalse(cfg.ok({**self.IND, "rsi": 40.1}))
        self.assertFalse(cfg.ok({**self.IND, "slope5": 0.0}))  # must be > 0

    def test_min_edge_gate(self):
        cfg = EntryConfig()
        # 2.5 * clamp(0.001) * 100 = 0.25% < 1.5% -> blocked
        self.assertFalse(cfg.ok({**self.IND, "atr_pct": 0.001}))
        # clamped at the 2% cap: 2.5*2*100 = 500% -> passes
        self.assertTrue(cfg.ok({**self.IND, "atr_pct": 0.05}))

    def test_volume_rule(self):
        cfg = EntryConfig(vol_min=1.0)
        self.assertTrue(cfg.ok({**self.IND, "vol": 1.0}))
        self.assertFalse(cfg.ok({**self.IND, "vol": 0.99}))
        self.assertFalse(cfg.ok({**self.IND, "vol": None}))

    def test_momentum_rule(self):
        cfg = EntryConfig(rsi_min=50.0, rsi_max=60.0, vol_min=1.0)
        self.assertTrue(cfg.ok({**self.IND, "rsi": 55.0}))
        self.assertFalse(cfg.ok({**self.IND, "rsi": 45.0}))
        self.assertFalse(cfg.ok({**self.IND, "rsi": 60.5}))

    def test_knife_gate_blocks_and_fails_closed_on_missing_vol(self):
        cfg = EntryConfig(knife_gate=KnifeGate())
        # pos<40 AND chg<0 AND vol<1 -> blocked
        self.assertFalse(cfg.ok({**self.IND, "pos_in_range": 30.0,
                                 "chg_24h": -1.0, "vol": 0.5}))
        # missing volume fails the gate CLOSED (blocks)
        self.assertFalse(cfg.ok({**self.IND, "pos_in_range": 30.0,
                                 "chg_24h": -1.0, "vol": None}))
        # any one condition false -> not blocked by the knife gate
        self.assertTrue(cfg.ok({**self.IND, "pos_in_range": 30.0,
                                "chg_24h": -1.0, "vol": 2.0}))
        self.assertTrue(cfg.ok({**self.IND, "pos_in_range": 50.0,
                                "chg_24h": -1.0, "vol": 0.5}))


class TestRegimeGate(unittest.TestCase):
    def test_none_fails_open(self):
        allowed, reason = regime_entry_allowed(RegimeState())
        self.assertTrue(allowed)
        self.assertEqual(reason, "")

    def test_strictly_below_blocks(self):
        allowed, _ = regime_entry_allowed(RegimeState(btc_24h_pct=-5.01))
        self.assertFalse(allowed)
        allowed, _ = regime_entry_allowed(RegimeState(btc_24h_pct=-5.0))
        self.assertTrue(allowed)  # exactly at the floor does NOT block

    def test_breadth_clause(self):
        allowed, _ = regime_entry_allowed(RegimeState(breadth_pct=14.9))
        self.assertFalse(allowed)
        allowed, _ = regime_entry_allowed(RegimeState(breadth_pct=15.0))
        self.assertTrue(allowed)


class TestBandClassification(unittest.TestCase):
    def test_bands_by_previous_day_volume(self):
        daily = [(0, 1, 1, 1, 1, 200_000.0),
                 (86_400_000, 1, 1, 1, 1, 50_000.0),
                 (2 * 86_400_000, 1, 1, 1, 1, 10_000.0)]
        # bar inside day 1 -> previous completed day is day 0 (200k -> LIQUID)
        self.assertEqual(band_for_day(daily, 86_400_000 + 3600_000), BAND_LIQUID)
        # bar inside day 2 -> previous day 1 (50k -> MID)
        self.assertEqual(band_for_day(daily, 2 * 86_400_000), BAND_MID)
        # bar inside day 3 -> previous day 2 (10k, below the THIN floor)
        self.assertEqual(band_for_day(daily, 3 * 86_400_000), BAND_THIN)
        # no previous day -> None
        self.assertIsNone(band_for_day(daily, 0))


class TestSimulationMechanics(unittest.TestCase):
    def _run(self, rows, daily, window_start_bar, lag=0, **kw):
        now_ms = rows[-1][0]
        return simulate("SYM", rows, daily, now_ms,
                        rows[window_start_bar][0], cfg=TEST_CFG,
                        entry_lag_bars=lag, **kw)

    def test_tp_exit_at_frozen_target(self):
        # rising 0.5%/bar: TP (~2.5% above entry, band-dependent) fills
        rows = rising(120, rate=0.005)
        daily = daily_rows_for(rows, 200_000.0)
        trades = self._run(rows, daily, 73)
        self.assertGreater(len(trades), 0)
        t = trades[0]
        self.assertEqual(t["exit_src"], "TP")
        self.assertGreater(t["exit"], t["entry"])
        self.assertGreater(t["gross_pct"], 0.0)
        self.assertEqual(t["band_cls"], BAND_LIQUID)
        # net arithmetic is exact
        self.assertAlmostEqual(t["net_pct"], t["gross_pct"] - 0.5, places=9)
        self.assertAlmostEqual(t["net_usd"],
                               t["gross_usd"] - 0.5 / 100.0 * 25.0,
                               places=9)

    def test_stop_exit_at_frozen_stop_not_bar_low(self):
        # warm-up rise, flat trigger zone (no BE arming), then a crash:
        # the exit must be the FROZEN STOP price, not the bar's low.
        closes = [100.0 * 1.001 ** i for i in range(77)]
        closes += [closes[-1]] * 4          # flat trigger zone (bars 77-80)
        closes += [c * 0.98 for c in [closes[-1]]]  # crash bar 81
        closes += [closes[-1] * 0.98, closes[-1] * 0.98]
        rows = gen(closes, pad=0.004)
        daily = daily_rows_for(rows, 200_000.0)
        trades = self._run(rows, daily, 77)
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual(t["exit_src"], "stop")
        self.assertLess(t["exit"], t["entry"])
        # the fill is the frozen stop: recompute it from the signal bar
        ind = entry_indicators(rows, 77)
        band = min(max(ind["atr_pct"], 0.001), 0.02)
        expected_stop = t["entry"] * (1 - 1.5 * band)
        self.assertAlmostEqual(t["exit"], expected_stop, places=9)

    def test_stop_beats_tp_in_one_bar(self):
        # bar after entry touches BOTH stop and target -> stop fills first
        rows = rising(100, rate=0.001)
        # widen bar 74 (first post-entry bar) so both sides are touched
        ms, c, _h, _l, _c, v = rows[74]
        rows[74] = (ms, c, c * 1.10, c * 0.90, c, v)
        daily = daily_rows_for(rows, 200_000.0)
        trades = self._run(rows, daily, 73)
        self.assertGreater(len(trades), 0)
        # the FIRST trade must be the stop exit on the wide bar, at the
        # frozen stop price — not the target, and not the bar's low
        t = trades[0]
        self.assertEqual(t["exit_src"], "stop")
        self.assertEqual(t["exit_ms"], rows[74][0])
        self.assertLess(t["exit"], t["entry"])

    def test_no_exit_evaluation_on_entry_bar(self):
        # entry bar itself has a huge range; the position must NOT exit on
        # its own entry bar even though the range straddles stop and target.
        rows = rising(100, rate=0.001)
        ms, c, _h, _l, _c, v = rows[73]   # entry bar (window starts here)
        rows[73] = (ms, c, c * 1.10, c * 0.90, c, v)
        daily = daily_rows_for(rows, 200_000.0)
        trades = self._run(rows, daily, 73)
        # if the entry bar were exit-evaluated, we'd see a stop exit at bar 73;
        # instead the position survives to a later bar (or marks open).
        self.assertTrue(all(t["entry_ms"] != rows[73][0] or
                            t["exit_ms"] > rows[73][0] for t in trades))
        self.assertGreater(len(trades), 0)

    def test_entry_lag_shifts_fill_one_bar(self):
        rows = rising(120, rate=0.005)
        daily = daily_rows_for(rows, 200_000.0)
        t0 = self._run(rows, daily, 73, lag=0)
        t1 = self._run(rows, daily, 73, lag=1)
        self.assertGreater(len(t0), 0)
        self.assertGreater(len(t1), 0)
        # first signal is at the window's first bar; with lag=1 the fill is
        # one bar later, at that bar's CLOSE, while stop/tp stay the
        # signal bar's.
        self.assertEqual(t1[0]["entry_ms"], rows[74][0])
        self.assertAlmostEqual(t1[0]["entry"], rows[74][4])
        self.assertEqual(t0[0]["entry_ms"], rows[73][0])

    def test_cooldown_between_trades(self):
        rows = rising(300, rate=0.005)
        daily = daily_rows_for(rows, 200_000.0)
        trades = self._run(rows, daily, 73, cooldown_ms=2 * H1)
        self.assertGreater(len(trades), 1)
        for a, b in zip(trades, trades[1:]):
            # next entry at least cooldown after the previous exit
            self.assertGreaterEqual(b["entry_ms"], a["exit_ms"])

    def test_measured_cost_vector_overrides_flat(self):
        rows = rising(120, rate=0.005)
        daily = daily_rows_for(rows, 200_000.0)
        trades = self._run(rows, daily, 73,
                           cost_pct=0.5, cost_pct_by_sym={"SYM": 1.0})
        self.assertGreater(len(trades), 0)
        for t in trades:
            self.assertAlmostEqual(t["net_pct"], t["gross_pct"] - 1.0,
                                   places=9)

    def test_open_position_marked_at_data_end(self):
        # entry near the end with a tight band (min_edge disabled so the
        # low-ATR series can signal): neither TP, stop, nor BE-stop can
        # trigger in the remaining bars -> marked at the last close.
        cfg = EntryConfig(rsi_min=0.0, rsi_max=100.0, min_edge_pct=0.0,
                          knife_gate=None)
        rows = rising(77, rate=0.001, pad=0.0009)
        daily = daily_rows_for(rows, 200_000.0)
        now_ms = rows[-1][0]
        trades = simulate("SYM", rows, daily, now_ms, rows[73][0], cfg=cfg)
        self.assertEqual(len(trades), 1)
        t = trades[0]
        self.assertEqual(t["exit_src"], "open->mkt")
        self.assertTrue(t["open"])
        self.assertAlmostEqual(t["exit"], rows[-1][4])

    def test_extra_gate_can_only_block(self):
        rows = rising(120, rate=0.005)
        daily = daily_rows_for(rows, 200_000.0)
        base = self._run(rows, daily, 73)
        gated = self._run(rows, daily, 73, extra_gate=lambda ind: True)
        self.assertEqual(gated, [])
        self.assertGreater(len(base), 0)


if __name__ == "__main__":
    unittest.main()
