# Case study — how a "validated" strategy turned out to have no edge

This is the story the harness was built to tell, with the real numbers.
It is included because the most valuable output of a validation discipline
is rarely "here is your edge" — it is "here is exactly where the belief in
the edge came from, and why it was wrong," arrived at cheaply and on
paper.

## The system

A swing-trading system on a US exchange: ~$27 per trade, four concurrent
positions, a 1-hour-bar dip-buy rule (RSI 30–40 over a 72-bar window,
positive 5-bar slope, a falling-knife gate, a volatility-scaled minimum-
edge gate, a market-regime floor), frozen ATR-scaled stops (1.5×) and
targets (2.5×), breakeven arming at +0.5%. An LLM layer could veto
machine-proposed entries (never add them). Everything ran on paper against
live prices for months before any real-money decision.

## What was believed, and in what order the beliefs died

### Belief 1: "the strategy is net-positive" (pooled acceptance)

The rule-selection harness "accepted" the configuration 4/4 on a pooled
bucket of 29 trades over a 30-day window: **+1.17 USDT net, +0.040 per
trade** at the modeled 0.5% round-trip cost. Re-costed at the venue's real
fees plus a 5bp-per-side spread assumption: **+3.80 net, +0.131 per
trade** — better, but still not significant (t = +1.49; the 95% interval
touched zero; dropping the single best trade cut the edge to +0.092).

### Belief 2 (the one that mattered): "the edge is real but small" → band segmentation killed it

The pooled bucket mixed three liquidity bands (by previous-day volume):
LIQUID (≥$100K/day — *every symbol the live board could trade*), MID
($25–100K), and THIN (<$25K — excluded by design, labeled "reference
data" in the harness's own docs).

| Band | n | W/L | @ modeled cost | @ real+5bp | Gross verdict |
|---|---|---|---|---|---|
| LIQUID (tradeable) | 4 | 0/4 | −1.41 | −1.05 | **negative at ANY cost, incl. zero** |
| MID | 6 | 2/4 | −0.80 | −0.25 | ~zero |
| THIN (excluded) | 19 | 8/11 | +3.38 | +5.10 | the entire "edge" |

The tradeable population was never accepted on its own — the pooled
acceptance hid it. The band the system could trade was gross-negative
before costs even entered. (LIQUID n=4 is tiny; an earlier, larger LIQUID
sample of n=21 was also ≈ zero. The story did not change with n.)

### Belief 3: "the THIN-band edge at least exists" → measured costs killed it

The THIN band's +0.268/trade "edge" rested on a flat spread assumption.
A week of live top-of-book sampling (5-minute interval, top-5 levels,
$27-order sweep cost) fitted real per-symbol costs: the THIN names ran
**40–1,800 bps round trip** (one symbol: 1,800 bps; a dead book: 725 bps).
Re-running the same 29 trades at measured per-symbol costs:

| Band | n | /trade (lag 0) | /trade (lag 1) |
|---|---|---|---|
| LIQUID | 4 | −0.240 | −0.314 |
| MID | 6 | −0.096 | +0.093 (n=3 closed — noise) |
| THIN | 19 | **−0.554** | −0.669 |
| Pooled (reference only) | 29 | −0.416 | −0.462 |

The phantom edge was an artifact of the cost guess. It was never there.

### Belief 4: "maybe live entry timing is the problem" → the lag check closed the door

Re-running with `entry_lag_bars=1` (the conservative bound on the live
system's ~45-minute evaluation lag) worsened every signal-bearing band
(THIN t = −2.45). There was no edge for timing-parity work to protect.

### Belief 5: "the acceptance window will confirm it" → power analysis had already said no

At the observed per-trade σ ≈ 0.48, proving a +0.13/trade edge at 80%
power required **n ≈ 105 trades**. The pre-registered window's n ≥ 30 was
a sanity gate from the start. (This arithmetic was added to the
pre-registration *while the window was still at n=1* — that ordering is
the whole point.)

## The live paper record, for completeness

- LLM-assisted arm: −88.36 USDT headline on a 1,000 USDT paper account
  (−68.59 after removing a known accounting artifact), over ~2 months.
- Pure mechanical baseline arm (the same rule, no LLM): +0.33 on 5 closed
  trades — indistinguishable from zero, as expected when the rule has no
  edge.
- The LLM veto layer rejected ~81% of machine proposals in its window —
  above the project's own pre-registered ">50% means the machine rule is
  wrong" threshold. Consistent with: the machine rule proposes noise.

## The verdict, and what it was worth

**Do not go live.** Both the measured record and the re-validated
simulation agreed, and the agreement was not luck — each discipline
(band segmentation, measured costs, lag sensitivity, power arithmetic)
independently removed one layer of the belief, and the layers came off in
a consistent direction.

What the discipline was worth: the entire cost of being wrong was months
of paper trading and one week of book sampling. The alternative — finding
out the same way with real money at $27/trade — would have cost the same
percentage of a real account, plus the judgment that comes from having
lost it. The harness's product was never profit. It was a truth that
arrived cheaply, in the right order, before the money did.

## Reproducing the numbers

The re-validation run that produced the tables above is reproducible from
the source project's kline cache and cost vector via:

```bash
python3 -m validation_harness validate --klines cache.json \
    --cost-vector cost_vector.json --window-days 30 --lag 0
python3 -m validation_harness validate --klines cache.json \
    --cost-vector cost_vector.json --window-days 30 --lag 1
```

The simulation core is parity-checked against the reference
implementation (55 symbols / 113 real trades, zero mismatches); the
statistics module reproduces the source project's reported t-statistics
and break-even costs.
