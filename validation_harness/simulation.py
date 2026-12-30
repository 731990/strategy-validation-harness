"""Bar-level strategy simulation with the validation disciplines baked in.

This module simulates a long-only, fixed-stop/fixed-target strategy on a
1-hour (or any fixed-interval) kline series and produces a closed-trade
list with per-trade gross/net P&L, liquidity-band classification, and
optional entry-timing lag.  It is deliberately small and pure: klines in,
trades out, no I/O, no globals that matter.

The disciplines encoded here are the ones that survived contact with a
real (paper) trading system — see docs/methodology.md:

1. NO LOOK-AHEAD.  The entry decision at bar ``i`` uses only bars up to
   and including ``i``'s CLOSE.  Exits are evaluated starting from the bar
   AFTER the entry bar; the entry bar's own high/low are never used for
   exits (an early draft of the source harness had exactly this bug).

2. CONSERVATIVE INTRA-BAR RESOLUTION.  When both the stop and the target
   are touched inside one bar, the STOP is assumed to fill first.  This
   overstates losses slightly; the alternative (target-first) is how
   backtests lie to themselves.

3. MEASURED COSTS, NOT HOPES.  Net P&L = gross - cost, where cost comes
   from a measured per-symbol cost vector (see :mod:`.costs`) or an
   explicitly conservative flat fallback.  The flat default here is
   deliberately pessimistic; production runs used the venue's verified
   fees plus a measured sweep deviation.

4. ENTRY-TIMING LAG IS MEASURED, NOT ASSUMED AWAY.  ``entry_lag_bars=k``
   fills a signal at bar ``i+k``'s close while keeping the SIGNAL bar's
   stop/target/information set.  If a strategy's edge only exists at
   bar-close fills, it will not survive live evaluation cadence.

5. POPULATION SEGMENTATION.  Trades are tagged with the liquidity band of
   their signal day (see :func:`band_for_day`).  Acceptance statistics
   must be computed on the population the system will actually trade —
   pooled numbers across bands have hidden negative tradeable populations
   in the source project (docs/case-study.md).

6. THE VETO PROPERTY.  Every gate (entry config, ``extra_gate``, regime
   gate) can only REDUCE entries.  Nothing here can add, resize, or
   rescue a position.  Overlays that "help" by adding entries are a
   different (and much more dangerous) design.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Sequence

from .indicators import KlineRow, atr_pct_wilder, rsi_wilder

H1 = 3_600_000
H1D = 86_400_000

# --- defaults (the source project's validated configuration; all are
#     parameters — nothing here is sacred except the semantics) ---------

NOTIONAL = 25.0        # harness sizing per trade, in account currency
COST_PCT = 0.5         # flat round-trip cost % (FALLBACK — see costs.py;
                       # production runs pass a measured cost vector)
MAX_POS = 4            # concurrent positions per symbol in this simulator
COOLDOWN_MS = 30 * 60 * 1000   # per-symbol cooldown after an exit
TP_MULT = 2.5          # target = entry * (1 + TP_MULT * band)
SL_MULT = 1.5          # stop   = entry * (1 - SL_MULT * band)
VOL_FLOOR, VOL_CAP = 0.001, 0.02   # ATR%-band clamp
BE_ARM_PCT = 0.5       # breakeven stop arms at HWM >= entry * 1.005

# Liquidity-band floors, on the PREVIOUS COMPLETED day's quote volume.
LIQUID_FLOOR = 100_000.0   # the tradeable population, by default
THIN_FLOOR = 25_000.0      # below this: reference-only in the source project

BAND_LIQUID = "LIQUID"
BAND_MID = "MID"
BAND_THIN = "THIN"

# The minimum history a signal needs before it is allowed to fire: a full
# RSI window.  A shorter history silently clamps indicator windows and can
# trigger on indicators that were never measured (a real bug found in the
# source project — S120).
MIN_SIGNAL_BARS = 72


# ---------------------------------------------------------------------------
# liquidity-band classification (no look-ahead: previous completed day)
# ---------------------------------------------------------------------------

def band_for_day(daily_rows: Sequence[KlineRow], bar_ms: int,
                 liquid_floor: float = LIQUID_FLOOR,
                 thin_floor: float = THIN_FLOOR) -> str | None:
    """Band label for the bar starting at ``bar_ms``, using the previous
    COMPLETED calendar day's quote volume.  ``None`` = no daily data (the
    caller decides how to treat it; the simulator treats it as THIN)."""
    day_start = (bar_ms // H1D) * H1D
    prev = None
    for r in daily_rows:
        if r[0] < day_start:
            prev = r
        elif r[0] >= day_start:
            break
    if prev is None:
        return None
    qv = prev[5]
    if qv >= liquid_floor:
        return BAND_LIQUID
    if qv >= thin_floor:
        return BAND_MID
    return BAND_THIN


# ---------------------------------------------------------------------------
# point-in-time indicators at the decision bar
# ---------------------------------------------------------------------------

def entry_indicators(rows: Sequence[KlineRow], i: int) -> dict | None:
    """All point-in-time indicators the entry rule may read, at bar ``i``
    (decided at the bar CLOSE).  Returns ``None`` when history is
    insufficient.  Fields: rsi, atr_pct, chg_24h, pos_in_range, vol,
    sma20_dev, slope5."""
    closes = [r[4] for r in rows]
    c = closes[i]
    if c <= 0:
        return None
    rsi = rsi_wilder(closes[i - 71:i + 1])
    atr_pct = atr_pct_wilder(rows, i)
    if rsi is None or atr_pct is None:
        return None
    if i < 24:
        return None
    chg_24h = (c / closes[i - 24] - 1.0) * 100.0
    hi24 = max(r[2] for r in rows[i - 23:i + 1])
    lo24 = min(r[3] for r in rows[i - 23:i + 1])
    pos_in_range = ((c - lo24) / (hi24 - lo24) * 100.0
                    if (hi24 - lo24) > 1e-9 else 50.0)
    den = sum(r[5] for r in rows[i - 23:i + 1]) / 24.0
    vol = rows[i][5] / den if den > 0 else None
    sma20 = sum(closes[i - 19:i + 1]) / 20.0
    sma20_dev = (c - sma20) / sma20 * 100.0
    slope5 = (c / closes[i - 5] - 1.0) * 100.0
    return {"rsi": rsi, "atr_pct": atr_pct, "chg_24h": chg_24h,
            "pos_in_range": pos_in_range, "vol": vol,
            "sma20_dev": sma20_dev, "slope5": slope5}


# ---------------------------------------------------------------------------
# entry configuration (config-driven; gates may only BLOCK)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class KnifeGate:
    """The "falling knife" block: skip dips that are still accelerating
    downward on below-average volume.  Blocks when ALL THREE hold:
    ``pos_in_range < pos_max_pct`` AND ``chg_24h < chg_max_pct`` AND
    (``vol is None`` OR ``vol < vol_min``).  ``None``-volume fails the
    gate closed (blocks), matching the source system's live semantics."""
    pos_max_pct: float = 40.0
    chg_max_pct: float = 0.0
    vol_min: float = 1.0

    def blocks(self, ind: dict) -> bool:
        return (ind["pos_in_range"] < self.pos_max_pct
                and ind["chg_24h"] < self.chg_max_pct
                and (ind["vol"] is None or ind["vol"] < self.vol_min))


@dataclass(frozen=True)
class EntryConfig:
    """A fully specified entry rule.  Semantics are strict so that
    configurations map 1:1 onto the source system's named rules:

      base dip   = EntryConfig()                          (30 < rsi <= 40, slope5 > 0)
      + volume   = EntryConfig(vol_min=1.0)               (base AND vol >= 1)
      momentum   = EntryConfig(rsi_min=50, rsi_max=60, vol_min=1.0)

    ``min_edge_pct`` is the volatility-scaled minimum-edge gate: the
    trade's target must be worth at least this much percent of the
    notional given clamped ATR — otherwise the edge cannot cover costs.
    """
    rsi_min: float = 30.0        # exclusive: rsi > rsi_min
    rsi_max: float = 40.0        # inclusive: rsi <= rsi_max
    vol_min: float | None = None  # when set: vol >= vol_min required
    min_edge_pct: float = 1.5
    # The knife gate is ON by default: the source system's validated
    # configuration ran with it (``use_g1=True``).  Pass ``None`` to
    # disable it deliberately.
    knife_gate: KnifeGate | None = KnifeGate()

    def ok(self, ind: dict) -> bool:
        if not (self.rsi_min < ind["rsi"] <= self.rsi_max):
            return False
        if ind["slope5"] <= 0:
            return False
        if self.vol_min is not None and (ind["vol"] is None
                                         or ind["vol"] < self.vol_min):
            return False
        edge = TP_MULT * min(max(ind["atr_pct"], VOL_FLOOR), VOL_CAP) * 100.0
        if edge < self.min_edge_pct:
            return False
        if self.knife_gate is not None and self.knife_gate.blocks(ind):
            return False
        return True


# ---------------------------------------------------------------------------
# regime gate (market-level; None clauses fail OPEN)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RegimeGateConfig:
    """Market-level entry floors.  ``None`` fields in :class:`RegimeState`
    fail OPEN — a clause that cannot be evaluated does not block.  That is
    a deliberate choice with a cost: fail-open semantics bias any measured
    "veto value" toward zero, so measurement runs must segment on it."""
    breadth_floor_pct: float = 15.0
    btc_24h_floor_pct: float = -5.0
    eth_24h_floor_pct: float = -5.0


@dataclass(frozen=True)
class RegimeState:
    """A point-in-time tape snapshot (breadth + majors 24h change)."""
    breadth_pct: float | None = None
    btc_24h_pct: float | None = None
    eth_24h_pct: float | None = None


def regime_entry_allowed(regime: RegimeState,
                         cfg: RegimeGateConfig = RegimeGateConfig()
                         ) -> tuple[bool, str]:
    """Pure per-bar regime floor at ENTRY.  Returns ``(allowed, reason)``;
    a clause blocks only when its value is STRICTLY below the floor."""
    if (regime.btc_24h_pct is not None
            and regime.btc_24h_pct < cfg.btc_24h_floor_pct):
        return False, f"btc_24h {regime.btc_24h_pct:.2f}% below floor"
    if (regime.eth_24h_pct is not None
            and regime.eth_24h_pct < cfg.eth_24h_floor_pct):
        return False, f"eth_24h {regime.eth_24h_pct:.2f}% below floor"
    if (regime.breadth_pct is not None
            and regime.breadth_pct < cfg.breadth_floor_pct):
        return False, f"breadth {regime.breadth_pct:.1f}% below floor"
    return True, ""


# ---------------------------------------------------------------------------
# the proposer (pure)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EntryProposal:
    """A machine entry proposal: symbol, signal time, fill reference,
    frozen stop/target, the clamped ATR band, and the indicator snapshot
    that justified it (kept for audit: every proposal must be
    reproducible from its indicators)."""
    symbol: str
    entry_ms: int
    entry: float
    stop: float
    tp: float
    band: float
    indicators: dict


def propose_entry(symbol: str,
                  rows: Sequence[KlineRow],
                  i: int,
                  cfg: EntryConfig = EntryConfig(),
                  regime: RegimeState | None = None,
                  regime_cfg: RegimeGateConfig | None = None,
                  extra_gate: Callable[[dict], bool] | None = None,
                  ) -> EntryProposal | None:
    """At the CLOSE of bar ``i``, does the system propose an entry?

    ``regime=None`` disables the regime gate.  ``extra_gate`` is a pure
    predicate over the indicator snapshot; returning True BLOCKS (the veto
    property: gates only reduce).
    """
    ind = entry_indicators(rows, i)
    if ind is None or not cfg.ok(ind):
        return None
    if extra_gate is not None and extra_gate(ind):
        return None
    if regime is not None:
        allowed, _reason = regime_entry_allowed(regime,
                                                regime_cfg or RegimeGateConfig())
        if not allowed:
            return None
    c = rows[i][4]
    band = min(max(ind["atr_pct"], VOL_FLOOR), VOL_CAP)
    return EntryProposal(
        symbol=symbol, entry_ms=rows[i][0], entry=c,
        stop=c * (1 - SL_MULT * band), tp=c * (1 + TP_MULT * band),
        band=band, indicators=ind,
    )


# ---------------------------------------------------------------------------
# simulation
# ---------------------------------------------------------------------------

def _close(pos: dict, trades: list, n_open: list, notional: float,
           cost_pct: float,
           cost_by_sym: dict[str, float] | None) -> None:
    gross_pct = (pos["exit"] / pos["entry"] - 1.0) * 100.0
    eff_cost = cost_pct
    if cost_by_sym:
        c = cost_by_sym.get(pos["sym"])
        if c is not None:
            eff_cost = c
    net_pct = gross_pct - eff_cost
    trades.append({
        "sym": pos["sym"], "entry_ms": pos["entry_ms"],
        "exit_ms": pos["exit_ms"], "entry": pos["entry"], "exit": pos["exit"],
        "exit_src": pos["exit_src"], "band_cls": pos["band_cls"],
        "gross_pct": gross_pct, "net_pct": net_pct,
        "gross_usd": gross_pct / 100.0 * notional,
        "net_usd": net_pct / 100.0 * notional,
        "ind": pos["ind"], "open": pos.get("open", False),
    })
    n_open[0] -= 1


def _exit_step(pos: dict, rows: Sequence[KlineRow], i: int, now_ms: int,
               trades: list, n_open: list, notional: float, cost_pct: float,
               cost_by_sym: dict[str, float] | None) -> bool:
    """Evaluate exits on bar ``i``.  Returns True when the position closed.

    Order of operations (conservative, deliberate):
      1. stop checked against the bar's LOW first (stop-before-target);
      2. then target against the bar's HIGH;
      3. breakeven arming updates the high-water mark AFTER the exit
         checks, so a bar cannot arm its own stop;
      4. at end of data, an open position is marked at the last close
         (flagged ``open=True`` so analysts can exclude or treat it).
    """
    ms, _o, h, l, c, _qv = rows[i]
    if l <= pos["stop"]:
        pos["exit_ms"], pos["exit"], pos["exit_src"] = ms, pos["stop"], "stop"
        if (pos["stop"] >= pos["entry"] - 1e-12
                and pos["stop"] > pos["entry"] * (1 - SL_MULT * pos["band"]) + 1e-12):
            pos["exit_src"] = "BE-stop"
        _close(pos, trades, n_open, notional, cost_pct, cost_by_sym)
        return True
    if h >= pos["tp"]:
        pos["exit_ms"], pos["exit"], pos["exit_src"] = ms, pos["tp"], "TP"
        _close(pos, trades, n_open, notional, cost_pct, cost_by_sym)
        return True
    if h > pos["hwm"]:
        pos["hwm"] = h
    if pos["hwm"] >= pos["entry"] * (1 + BE_ARM_PCT / 100.0):
        pos["stop"] = max(pos["stop"], pos["entry"])
    if i == len(rows) - 1 and ms >= now_ms - 2 * H1:
        pos["exit_ms"], pos["exit"], pos["exit_src"] = ms, c, "open->mkt"
        pos["open"] = True
        _close(pos, trades, n_open, notional, cost_pct, cost_by_sym)
        return True
    return False


def simulate(symbol: str,
             rows: Sequence[KlineRow],
             daily_rows: Sequence[KlineRow],
             now_ms: int,
             window_start_ms: int,
             cfg: EntryConfig = EntryConfig(),
             regime_for_bar: Callable[[int], RegimeState | None] | None = None,
             regime_cfg: RegimeGateConfig | None = None,
             extra_gate: Callable[[dict], bool] | None = None,
             notional: float = NOTIONAL,
             cost_pct: float = COST_PCT,
             cost_pct_by_sym: dict[str, float] | None = None,
             entry_lag_bars: int = 0,
             max_pos: int = MAX_POS,
             cooldown_ms: int = COOLDOWN_MS,
             ) -> list[dict]:
    """Closed-trade list for one symbol over ``[window_start_ms, now_ms]``.

    ``rows``: hourly (or fixed-interval) klines, oldest first, covering at
    least ``MIN_SIGNAL_BARS`` bars before the window start (indicator
    warm-up).  ``daily_rows``: daily klines for band classification.

    ``regime_for_bar(bar_open_ms) -> RegimeState | None`` supplies the
    per-bar tape snapshot for the entry-time regime gate.

    ``cost_pct_by_sym``: measured per-symbol round-trip cost % (see
    :mod:`.costs`); takes precedence over the flat ``cost_pct`` for the
    symbol when present.

    ``entry_lag_bars=k``: a signal on bar ``i`` fills at bar ``i+k``'s
    CLOSE, carrying the signal bar's stop/target/indicators (the
    information set stays the signal's; only fill price/time move).  While
    a signal is pending, no further signals fire; if the position cap is
    full at fill time the signal goes stale; a pending signal never
    filled by data end produces no trade.

    Position cap and cooldown are PER SYMBOL in this simulator (a global
    cap needs a merged timeline across symbols — do it in the caller if
    required, and document the difference).
    """
    trades: list = []
    open_pos = None
    pending = None                    # (prop, signal_ms) for lag>0
    last_exit_ms = -10 ** 16
    n_open = [0]

    for i in range(MIN_SIGNAL_BARS, len(rows)):
        ms, _o, _h, _l, c, _qv = rows[i]
        if ms < window_start_ms:
            # pre-window: still manage a position opened before the window
            if open_pos:
                if _exit_step(open_pos, rows, i, now_ms, trades, n_open,
                              notional, cost_pct, cost_pct_by_sym):
                    open_pos = None
            continue
        # fill a pending shifted entry at the lag bar's close
        if (pending is not None and open_pos is None
                and ms >= pending[1] + entry_lag_bars * H1):
            prop, sig_ms = pending
            pending = None
            if n_open[0] < max_pos:
                open_pos = {
                    "sym": symbol, "entry_ms": ms, "entry": c,
                    "stop": prop.stop, "tp": prop.tp,
                    "band": prop.band, "hwm": c,
                    "ind": prop.indicators,
                    # population classification = the SIGNAL bar's day
                    "band_cls": (band_for_day(daily_rows, sig_ms)
                                 or BAND_THIN),
                    "open": False,
                }
                n_open[0] += 1
                continue  # entry at this bar's close: NO exit eval this bar
            # capacity full at fill time -> the signal goes stale (dropped)
        if (open_pos is None and pending is None and n_open[0] < max_pos
                and ms - last_exit_ms >= cooldown_ms):
            regime = regime_for_bar(ms) if regime_for_bar is not None else None
            prop = propose_entry(symbol, rows, i, cfg=cfg, regime=regime,
                                 regime_cfg=regime_cfg, extra_gate=extra_gate)
            if prop is not None:
                if entry_lag_bars > 0:
                    pending = (prop, ms)
                else:
                    open_pos = {
                        "sym": symbol, "entry_ms": prop.entry_ms,
                        "entry": prop.entry,
                        "stop": prop.stop, "tp": prop.tp,
                        "band": prop.band, "hwm": prop.entry,
                        "ind": prop.indicators,
                        "band_cls": (band_for_day(daily_rows, ms)
                                     or BAND_THIN),
                        "open": False,
                    }
                    n_open[0] += 1
                continue  # entry (or pending): NO exit eval on the signal bar
        if open_pos:
            # position opened on a PRIOR bar — bar i's high/low are post-entry
            if _exit_step(open_pos, rows, i, now_ms, trades, n_open,
                          notional, cost_pct, cost_pct_by_sym):
                last_exit_ms = open_pos["exit_ms"]
                open_pos = None
    return trades
