# strategy-validation-harness

**Find out whether a trading rule survives real costs — before real money
does.** A stdlib-only Python harness for validating long-only bar-level
strategies under measured trading costs, liquidity-band-conditional
acceptance, entry-timing lag checks, and pre-registered statistics.

This is not a strategy. It is the instrument that decides whether a
strategy deserves to be run. It was extracted from a trading system that
ran for six months, and its whole reason for existing is that the system
*believed* it had an edge for a long time — and this harness is what
finally told it the truth, cheaply, on paper, before real money was at
stake.

## Why this exists

Three failure modes turned a "validated" strategy into a money-losing one
in the source project. Each is a trap most backtests walk into:

1. **Pooled acceptance hides the tradeable population.** The strategy was
   "accepted" on a pooled bucket of trades. Band-conditional analysis then
   showed the band the system could actually trade (liquid names) was
   gross-negative *at every cost level, including zero cost* — the entire
   apparent edge lived in thin names the system excluded by design.
2. **A guessed cost model manufactures phantom edges.** The flat
   round-trip cost assumption made a thin-name band look profitable
   (+0.27/trade). Measured per-symbol costs from a week of live top-of-book
   samples (40–1,800 bps round trip on those names) turned the same trades
   into −0.55/trade. The edge was an artifact of the guess.
3. **A small-n window cannot prove what it was built to confirm.** The
   pre-registered acceptance window needed n≥30; the observed per-trade
   σ made the trade count required to prove the hypothesized edge n≈105.
   The window was a sanity gate all along — better to know that *before*
   it closes than to argue about it after.

The harness encodes the fixes: measured costs, band-conditional reporting,
power analysis, entry-lag sensitivity, and statistics that say what they
cannot prove.

## Quick start

```bash
# validate a rule over a kline cache (JSON: {"SYM:1h": [[ms,o,h,l,c,qv],...], "SYM:1d": [...]})
python3 -m validation_harness validate --klines cache.json \
    --cost-vector cost_vector.json --window-days 30 --lag 0

# how many trades would it take to PROVE a hypothesized edge?
python3 -m validation_harness power --mean 0.13 --sd 0.48
```

Library use:

```python
from validation_harness import (simulate, EntryConfig, load_cost_vector,
                                measured_rt_cost_pct, band_report,
                                format_band_report, required_sample_size)

costs = load_cost_vector("cost_vector.json")
cost_by_sym = {s: measured_rt_cost_pct(s, costs) or 0.5
               for s in symbols}          # 0.5 = conservative flat fallback

trades = simulate("BTCUSD", rows_1h, rows_1d, now_ms, window_start,
                  cfg=EntryConfig(), cost_pct_by_sym=cost_by_sym,
                  entry_lag_bars=1)        # timing-divergence check

print(format_band_report(band_report(trades)))
```

Run the demo: `python3 examples/synthetic_demo.py`.

Tests (stdlib `unittest`, also runs under pytest):

```bash
python3 -m pytest tests/ -q        # or: python3 -m unittest discover tests
```

## What "validated" means here

The simulation core was parity-checked against the reference implementation
it was extracted from: **55 symbols / 113 trades of real 1-hour market
data, zero mismatches** (entry/exit times, prices, sources, bands, net P&L
identical to floating-point tolerance). The semantics — stop-before-target
on ambiguous bars, no exit evaluation on the entry bar, breakeven arming
from the high-water mark, per-symbol cooldowns — are the ones that survived
contact with a live paper-trading system.

## The disciplines (full text: [docs/methodology.md](docs/methodology.md))

1. **Measure costs; never guess them.** Per-symbol sweep costs from live
   book samples, verified venue fees, fail-open to a conservative flat
   fallback — never to zero.
2. **Accept on the tradeable population, never pooled.** Every band is
   reported; pooled numbers are labeled reference-only.
3. **Pre-register the closing rules** before data accrues. Criteria cannot
   be bent after the fact.
4. **State the power deficit before the window closes.** A sanity gate is
   not an edge proof.
5. **Measure entry-timing lag.** If the edge only exists at bar-close
   fills, live evaluation cadence will eat it.
6. **Admit in-sample selection.** A rule tuned on the same data it is
   validated on has not been validated.
7. **Segment fail-open behavior.** Any overlay that defaults to "proceed"
   when its data is missing biases every measurement toward zero; segment
   on it.

## Honest limitations

- This harness **does not find edges**. It tells you the truth about
  edges you bring to it. Most rules deserve the answer it gives.
- Bar-level simulation with frozen stops is not a fill model. No queue
  position, no partial fills, no adverse selection. It is a screening
  instrument, not a truth about live execution.
- Confidence intervals treat trades as iid; clustered trades make them
  optimistic. They are quoted as a floor on uncertainty, never a ceiling.
- The default rule (RSI 30–40 dip-buy with a knife gate) is an *example*
  carried over from the source project. It is not recommended. It exists
  so the harness has a concrete, parity-tested configuration to demo.

## The story (full text: [docs/case-study.md](docs/case-study.md))

The short version: a carefully built system believed it had a small edge.
Measured costs, band segmentation, a lag check, and a power calculation
each independently removed one layer of the belief, until nothing was left
but the honest conclusion: do not go live. The harness's value was never
profit — it was that the truth arrived in weeks of paper instead of
months of real losses.

## Disclaimer

This software is research and educational tooling. It is **not financial
advice** and not a recommendation to trade any instrument. Anything this
harness reports — including simulated or historical results — is not
indicative of future outcomes. Trading involves risk of loss; do not rely
on this software for investment decisions. See [LICENSE](LICENSE) for the
full no-warranty terms.

## License

MIT — see [LICENSE](LICENSE).
