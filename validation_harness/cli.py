"""Command-line entry point.

    python -m validation_harness validate --klines cache.json \
        [--cost-vector costs.json] [--flat-cost 0.5] [--window-days 30] \
        [--notional 25] [--lag 0] [--rule base|vol|momentum] \
        [--no-knife-gate] [--json trades.json]

    python -m validation_harness power --mean 0.13 --sd 0.48

``--klines`` expects the cache format produced by the reference pipeline:
a JSON object mapping ``"SYMBOL:INTERVAL"`` (interval ``1h`` or ``1d``)
to lists of ``[open_ms, open, high, low, close, quote_volume]`` rows.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from .analysis import (band_report, break_even_cost_pct, ex_best,
                       format_band_report, required_sample_size,
                       sign_test_pvalue, trade_stats)
from .costs import load_cost_vector, measured_rt_cost_pct
from .simulation import (H1D, EntryConfig, KnifeGate, simulate)


def _rule_cfg(name: str, knife: bool) -> EntryConfig:
    if name == "base":
        return EntryConfig(knife_gate=KnifeGate() if knife else None)
    if name == "vol":
        return EntryConfig(vol_min=1.0,
                           knife_gate=KnifeGate() if knife else None)
    if name == "momentum":
        return EntryConfig(rsi_min=50.0, rsi_max=60.0, vol_min=1.0,
                           knife_gate=KnifeGate() if knife else None)
    raise SystemExit(f"unknown rule {name!r} (base|vol|momentum)")


def _rows(cache: dict, sym: str, interval: str) -> list:
    raw = cache.get(f"{sym}:{interval}") or []
    out, seen = [], set()
    for k in raw:
        if k[0] not in seen:
            seen.add(k[0])
            out.append((int(k[0]), float(k[1]), float(k[2]), float(k[3]),
                        float(k[4]), float(k[5])))
    out.sort(key=lambda r: r[0])
    return out


def cmd_validate(args: argparse.Namespace) -> int:
    cache = json.loads(Path(args.klines).read_text())
    syms_1h = sorted(k[:-3] for k in cache if k.endswith(":1h"))
    syms_1d = sorted(k[:-3] for k in cache if k.endswith(":1d"))
    both = sorted(set(syms_1h) & set(syms_1d))
    if not both:
        print("no symbols with both 1h and 1d data", file=sys.stderr)
        return 2

    vec = load_cost_vector(args.cost_vector) if args.cost_vector else {}
    cost_by_sym: dict[str, float] = {}
    for sym in both:
        c = measured_rt_cost_pct(sym, vec)
        cost_by_sym[sym] = c if c is not None else args.flat_cost
    unmeasured = [s for s in both
                  if s not in (vec.get("symbols") or {})]

    last_bar = max(r[0] for s in both for r in _rows(cache, s, "1h")[-1:])
    now_ms = last_bar
    window_start = now_ms - args.window_days * H1D

    trades = []
    for sym in both:
        r1h = _rows(cache, sym, "1h")
        d1 = _rows(cache, sym, "1d")
        if len(r1h) < 100 or not d1:
            continue
        trades.extend(simulate(
            sym, r1h, d1, now_ms, window_start,
            cfg=_rule_cfg(args.rule, not args.no_knife_gate),
            notional=args.notional,
            cost_pct=args.flat_cost,
            cost_pct_by_sym=cost_by_sym,
            entry_lag_bars=args.lag,
        ))
    trades.sort(key=lambda t: t["entry_ms"])

    print(f"validation run — rule={args.rule} lag={args.lag} "
          f"window={args.window_days}d notional={args.notional}")
    print(f"  symbols: {len(both)} | cost vector: "
          f"{len(vec.get('symbols') or {})} measured symbols"
          + (f" | flat fallback {args.flat_cost}% for: {unmeasured}"
             if unmeasured and vec else ""))
    if not trades:
        print("  NO TRADES in window")
        return 0

    report = band_report(trades)
    print(format_band_report(report))

    pooled = report["POOLED_reference_only"]
    nets = [t["net_usd"] for t in trades]
    xb = trade_stats(ex_best(nets))
    print(f"\n  ex-best (drop single best trade): "
          f"net={xb.net:+.2f} /trade={xb.mean:+.3f}" if xb else "")
    print(f"  break-even RT cost: {break_even_cost_pct(trades):+.3f}%")
    if pooled and pooled.n > 1 and pooled.sd > 0:
        if pooled.mean > 0:
            need = required_sample_size(pooled.mean, pooled.sd)
            print(f"  power: proving a {pooled.mean:+.3f}/trade edge at 80% "
                  f"power needs n~{need:.0f} (window has {pooled.n})")
        else:
            print(f"  power: mean edge is NEGATIVE — no positive edge to "
                  f"prove at this window size ({pooled.n} trades)")
        print(f"  sign test (pooled, vs 50%): p="
              f"{sign_test_pvalue(pooled.wins, pooled.n):.3f}")

    if args.json:
        Path(args.json).write_text(json.dumps({
            "trades": trades,
            "bands": {b: (s.__dict__ if s else None)
                      for b, s in report.items()},
        }, indent=1, default=str))
        print(f"  wrote {args.json}")
    return 0


def cmd_power(args: argparse.Namespace) -> int:
    n = required_sample_size(args.mean, args.sd,
                             confidence=args.confidence, power=args.power)
    print(f"required n at {args.confidence:.0%} confidence / "
          f"{args.power:.0%} power for a {args.mean:+}/trade edge "
          f"(sd={args.sd}): {n:.0f} trades")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="validation_harness")
    sub = p.add_subparsers(dest="cmd", required=True)

    v = sub.add_parser("validate", help="simulate a rule over a kline cache")
    v.add_argument("--klines", required=True)
    v.add_argument("--cost-vector", default=None)
    v.add_argument("--flat-cost", type=float, default=0.5,
                   help="fallback RT cost %% for unmeasured symbols")
    v.add_argument("--window-days", type=int, default=30)
    v.add_argument("--notional", type=float, default=25.0)
    v.add_argument("--lag", type=int, default=0,
                   help="entry lag in bars (timing-divergence check)")
    v.add_argument("--rule", default="base",
                   choices=["base", "vol", "momentum"])
    v.add_argument("--no-knife-gate", action="store_true")
    v.add_argument("--json", default=None)
    v.set_defaults(func=cmd_validate)

    w = sub.add_parser("power", help="required sample size for an edge")
    w.add_argument("--mean", type=float, required=True)
    w.add_argument("--sd", type=float, required=True)
    w.add_argument("--confidence", type=float, default=0.95)
    w.add_argument("--power", type=float, default=0.80)
    w.set_defaults(func=cmd_power)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
