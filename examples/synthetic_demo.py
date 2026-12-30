"""End-to-end demo: generate a synthetic kline cache, run the validator
over it, and print the band-conditional report.

Run from the repo root:

    python3 examples/synthetic_demo.py

The synthetic data is engineered so the example rule fires a handful of
times in each liquidity band — enough to exercise the reporting path.  It
is NOT a strategy demonstration; real rules need real data.
"""
from __future__ import annotations

import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

H1 = 3_600_000
H1D = 86_400_000
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def gen_symbol(seed: int, n_hours: int, drift: float, vol: float,
               start: float = 100.0, vol_scale: float = 1.0):
    """Random-walk hourly closes with a per-symbol drift/vol.

    ``vol_scale`` sets the hourly quote volume so the synthetic symbols
    land in different liquidity bands (daily volume ~ 24 * scale).
    """
    rng = random.Random(seed)
    closes, c = [], start
    t0 = 1_700_000_000_000 // H1 * H1  # aligned epoch-ish start
    for i in range(n_hours):
        c *= 1.0 + drift + rng.gauss(0.0, vol)
        closes.append(round(c, 6))
    rows = []
    for i, c in enumerate(closes):
        ms = t0 + i * H1
        hi = c * (1 + abs(rng.gauss(0, vol)) + 0.001)
        lo = c * (1 - abs(rng.gauss(0, vol)) - 0.001)
        rows.append([ms, c, round(hi, 6), round(lo, 6), c,
                     round(rng.uniform(0.8, 1.2) * vol_scale, 2)])
    return rows


def daily_from(hours):
    out = {}
    for r in hours:
        day = r[0] // H1D * H1D
        d = out.setdefault(day, [day, 1.0, 1.0, 1.0, 1.0, 0.0])
        d[2] = max(d[2], r[2])
        d[3] = min(d[3], r[3])
        d[4] = r[4]
        d[5] += r[5]
    return [[d[0], d[1], d[2], d[3], d[4], round(d[5], 2)]
            for d in sorted(out.values())]


def main() -> int:
    cache = {}
    # three symbols with different liquidity profiles: daily quote volume
    # ~ 24 * hourly scale -> LIQUID >= 100K, MID 25-100K, THIN < 25K
    specs = [("LIQSYM", 2000, 0.00002, 0.004, 5_000),    # ~120K/day
             ("MIDSYM", 2000, 0.00001, 0.006, 1_500),    # ~36K/day
             ("THINSYM", 2000, -0.00001, 0.010, 400)]   # ~9.6K/day
    for seed, (sym, n, drift, vol, vscale) in enumerate(specs):
        hours = gen_symbol(seed, n, drift, vol, vol_scale=vscale)
        cache[f"{sym}:1h"] = hours
        cache[f"{sym}:1d"] = daily_from(hours)

    with tempfile.TemporaryDirectory() as td:
        cache_path = Path(td) / "cache.json"
        cache_path.write_text(json.dumps(cache))
        print("=== validate (lag 0, flat 0.5% cost) ===")
        r = subprocess.run(
            [sys.executable, "-m", "validation_harness", "validate",
             "--klines", str(cache_path), "--window-days", "60"],
            cwd=ROOT)
        print("\n=== validate (lag 1 — timing-divergence check) ===")
        subprocess.run(
            [sys.executable, "-m", "validation_harness", "validate",
             "--klines", str(cache_path), "--window-days", "60", "--lag", "1"],
            cwd=ROOT)
        print("\n=== power: what would it take to prove a +0.13/trade edge? ===")
        subprocess.run(
            [sys.executable, "-m", "validation_harness", "power",
             "--mean", "0.13", "--sd", "0.48"], cwd=ROOT)
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
