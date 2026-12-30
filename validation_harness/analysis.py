"""Validation statistics — the numbers a go/no-go decision is allowed to
rest on.

Everything here is deliberately conservative and explicitly caveated:

* Confidence intervals use the normal approximation on per-trade nets and
  treat trades as iid.  Clustered trades (same regime, same week) make
  these intervals OPTIMISTIC — they are a floor on the uncertainty, not a
  ceiling.  Say so whenever they are quoted.
* A small-n window is a SANITY GATE, not an edge proof.  :func:
  ``required_sample_size`` exists so the power deficit is stated BEFORE
  the window closes, not argued after.
* Pooled statistics across heterogeneous populations (liquidity bands,
  regimes) are reported only as ``reference`` — acceptance is computed on
  the tradeable population alone.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass


@dataclass(frozen=True)
class TradeStats:
    n: int
    wins: int
    losses: int
    net: float          # sum of per-trade net P&L
    mean: float         # net per trade
    sd: float           # per-trade standard deviation (0.0 when n < 2)
    t: float            # mean / (sd / sqrt(n)); nan when undefined
    ci95_lo: float      # mean - 1.96 * se (iid, optimistic — see module doc)
    ci95_hi: float


def trade_stats(nets: list[float]) -> TradeStats | None:
    """Descriptive stats + t + 95% CI for a list of per-trade net P&L."""
    n = len(nets)
    if n == 0:
        return None
    net = sum(nets)
    mean = net / n
    w = sum(1 for x in nets if x > 0)
    sd = statistics.stdev(nets) if n > 1 else 0.0
    if n > 1 and sd > 0:
        se = sd / math.sqrt(n)
        t = mean / se
        half = 1.96 * se
        ci = (mean - half, mean + half)
    else:
        t = float("nan")
        ci = (float("nan"), float("nan"))
    return TradeStats(n=n, wins=w, losses=n - w, net=net, mean=mean,
                      sd=sd, t=t, ci95_lo=ci[0], ci95_hi=ci[1])


def required_sample_size(mean_edge: float, sd: float,
                         confidence: float = 0.95,
                         power: float = 0.80) -> float:
    """Trades needed to detect ``mean_edge`` at the given confidence/power
    (two-sided normal approximation).  Quote this BEFORE a small-n window
    closes: at the source project's observed per-trade sd of ~0.48, a
    +0.13/trade edge needs n ~= 105 — its 30-trade window could never
    prove the edge it was built to confirm.
    """
    if mean_edge <= 0 or sd <= 0:
        return float("inf")
    nd = statistics.NormalDist()
    z_a = nd.inv_cdf(1.0 - (1.0 - confidence) / 2.0)
    z_b = nd.inv_cdf(power)
    return ((z_a + z_b) * sd / mean_edge) ** 2


def sign_test_pvalue(wins: int, n: int) -> float:
    """Two-sided exact binomial sign test against a 50% win rate.  A
    distribution-free sanity check on the win/loss split (it ignores
    magnitudes by design — that is the point)."""
    if n <= 0:
        return float("nan")
    lo = sum(math.comb(n, k) for k in range(0, wins + 1)) / (2 ** n)
    hi = sum(math.comb(n, k) for k in range(wins, n + 1)) / (2 ** n)
    return min(1.0, 2.0 * min(lo, hi))


def ex_best(nets: list[float]) -> list[float]:
    """The list with its single best trade removed — the cheapest honest
    answer to "is this one lucky trade?"."""
    if not nets:
        return []
    best = max(range(len(nets)), key=lambda i: nets[i])
    return nets[:best] + nets[best + 1:]


def break_even_cost_pct(trades: list[dict]) -> float:
    """The round-trip cost % at which the trade set's net P&L is zero:
    the mean gross %.  A strategy whose break-even cost sits BELOW the
    venue's real cost cannot be saved by better execution."""
    if not trades:
        return float("nan")
    return statistics.fmean(t["gross_pct"] for t in trades)


def band_report(trades: list[dict], band_key: str = "band_cls",
                bands: tuple[str, ...] = ("LIQUID", "MID", "THIN")) -> dict:
    """Per-band statistics PLUS a pooled line explicitly marked
    reference-only.  Acceptance decisions must be made per band — pooled
    numbers have hidden gross-negative tradeable populations behind
    positive-looking aggregates (docs/case-study.md)."""
    out: dict[str, object] = {}
    for b in bands:
        ts = [t for t in trades if t.get(band_key) == b]
        out[b] = trade_stats([t["net_usd"] for t in ts]) if ts else None
    pooled = trade_stats([t["net_usd"] for t in trades])
    out["POOLED_reference_only"] = pooled
    return out


def format_band_report(report: dict) -> str:
    """Human-readable rendering of :func:`band_report`."""
    lines = []
    for band, s in report.items():
        if s is None:
            lines.append(f"  {band:24} n=0")
            continue
        tag = "   (REFERENCE ONLY — never the acceptance number)" \
            if band.endswith("reference_only") else ""
        lines.append(
            f"  {band:24} n={s.n:<3} W/L={s.wins}/{s.losses:<3} "
            f"net={s.net:+8.2f}  /trade={s.mean:+7.3f}  t={s.t:+5.2f}"
            f"  CI95=[{s.ci95_lo:+.3f},{s.ci95_hi:+.3f}]{tag}")
    return "\n".join(lines)


def shifted_entry_divergence(trades_a: list[dict], trades_b: list[dict],
                             bands: tuple[str, ...] = ("LIQUID", "MID", "THIN"),
                             band_key: str = "band_cls") -> list[dict]:
    """Per-band mean net/trade for two runs (e.g. entry lag 0 vs 1) —
    the timing-fragility check.  Trades are re-timed between runs, so
    totals are compared, not paired.  A band whose edge survives lag but
    not bar-close fills is a scheduling problem; a band that fails both
    has no edge to protect."""
    rows = []
    for b in bands:
        ta = [t for t in trades_a if t.get(band_key) == b]
        tb = [t for t in trades_b if t.get(band_key) == b]
        ma = statistics.fmean(t["net_usd"] for t in ta) if ta else float("nan")
        mb = statistics.fmean(t["net_usd"] for t in tb) if tb else float("nan")
        rows.append({"band": b, "n_a": len(ta), "n_b": len(tb),
                     "mean_a": ma, "mean_b": mb,
                     "delta": (mb - ma) if ta and tb else float("nan")})
    return rows
