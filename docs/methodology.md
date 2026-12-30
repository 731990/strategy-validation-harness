# Methodology — the disciplines, in full

These are not suggestions. Each one corresponds to a specific way the
source system's belief in its own edge was wrong, and to a specific
mechanism in this harness that makes the error visible.

---

## 1. Measure costs; never guess them

**The failure:** the source project carried three contradictory cost
claims at once — a preset comment ("~0.1% taker"), the paper-fill engine
(0.5% round trip), and the validation harness (0.5% flat). The venue's
real cost was ~0.04% round trip in fees on liquid names — and 40–1,800
bps on the thin names where the strategy's "edge" lived. A flat number
that is wrong in one direction hides losses; wrong in the other, it
manufactures them.

**The mechanism:** `costs.py` consumes a *measured* cost vector: per-symbol
round-trip cost fitted from a week of live top-of-book samples (the
sweep cost of a realistic order, plus verified fees). Unmeasured symbols
fail open to a deliberately conservative flat fallback — never to zero,
never to a guess. The vector is versioned so producer and consumer cannot
drift.

**The rule:** if you cannot measure it, your net-P&L numbers are fiction,
and the harness will say so via the break-even-cost statistic: if a
strategy's break-even cost sits below the venue's real cost, no execution
improvement can save it.

## 2. Accept on the tradeable population, never pooled

**The failure:** the strategy was "accepted" (4/4) on a pooled bucket of
29 trades spanning three liquidity bands. Segmentation then showed the
liquid band — the only population the live system could trade — was
0 wins / 4 losses and gross-negative *at zero cost*. The pooled average
was carried by thin names the system excluded by design. Pooled
acceptance is how a system trades a population it never validated.

**The mechanism:** `analysis.band_report` reports every band separately
and prints the pooled line with an explicit `REFERENCE ONLY — never the
acceptance number` tag. `simulation.band_for_day` tags each trade with the
liquidity band of its *signal day* (previous completed day's volume — no
look-ahead).

**The rule:** define the tradeable population first (by volume, by venue,
by whatever your constraints are). Acceptance is computed on that
population alone. If the population is too small to accept on, that is
the finding.

## 3. Pre-register the closing rules before data accrues

**The failure mode:** windows that "close" whenever the numbers look
acceptable are not windows; they are opinions with extra steps.

**The mechanism:** process, not code — but the harness supports it: the
window's closing criteria (trade count, time, segmentation rules, what a
positive/negative result will and will NOT be taken to mean) are written
down while n is still small, and any amendment is appended with a date
*before* the window closes.

**The rule:** a verdict you are allowed to reinterpret is not a verdict.

## 4. State the power deficit before the window closes

**The failure:** the source project's acceptance window required n≥30
trades. The observed per-trade standard deviation (~0.48 on a ~$25
notional) meant proving a +0.13/trade edge at 80% power required n≈105.
The window could not confirm the hypothesis it was built to confirm —
and that was only visible if you did the arithmetic *beforehand*.

**The mechanism:** `analysis.required_sample_size` (normal approximation,
two-sided). Quote it in the window's pre-registration.

**The rule:** a small-n window is a sanity gate — it can rule things out,
it cannot prove things in. Say so before it closes, and footnote the
deficit at close.

## 5. Measure entry-timing lag; don't assume it away

**The failure mode:** the harness entered at bar close; the live system
re-evaluated on a coarser cadence and could act up to ~45 minutes late.
If an edge exists only at the exact bar-close price, live execution will
systematically miss it — and a backtest that never models this will never
tell you.

**The mechanism:** `simulate(entry_lag_bars=k)` fills a signal at bar i+k's
close while keeping the signal bar's stop/target/information set — the
timing moves, the knowledge does not. `analysis.shifted_entry_divergence`
reports per-band mean net/trade for lag 0 vs lag k.

**The rule:** run every candidate at lag 0 and lag 1 (on the decision
interval's grid). A band whose edge survives lag 0 but dies at lag 1 is a
scheduling problem worth fixing. A band that fails both has no edge to
protect — and parity work on its behalf is wasted effort.

## 6. Admit in-sample selection

**The failure mode:** the source project's entry rule (indicator bands,
thresholds, gate parameters) was *selected* on the same 30-day window it
was later "validated" on. In-sample by construction. No amount of
in-window significance testing changes that.

**The mechanism:** honesty in the report. The harness's output includes
the caveat template; the discipline is to state the selection history
alongside every number.

**The rule:** a rule tuned on data A and validated on data A is a
description of data A, not a prediction. Walk-forward splits and a second
regime episode are the minimum next step — and even then, the selection
history must travel with the result.

## 7. Segment fail-open behavior

**The failure mode:** the source project's LLM veto layer defaulted to
"proceed" whenever the local model was down. Measurement runs that pooled
veto-active and veto-down cycles measured neither the veto's value nor the
machine rule's — they measured a blend dominated by whichever state
occurred more often.

**The mechanism:** the simulator's gates are pure and deterministic (no
fail-open states of their own), but any overlay you add that can be
unavailable must be logged as such per-bar, and `band_report`-style
segmentation must split on it.

**The rule:** an overlay that defaults to "yes" when uncertain biases
every measurement toward the base case. Segment, or the measurement is
meaningless.

---

## Data hygiene (the small things that bite)

- **No exit evaluation on the entry bar.** The entry bar's high/low are
  not information about the position; using them is look-ahead. (An early
  draft of the source harness had exactly this bug.)
- **Stop before target on ambiguous bars.** When one bar straddles both,
  assume the stop filled. Overstating losses slightly is the price of not
  lying to yourself.
- **Minimum history before any signal.** Indicator windows must be full
  before a rule may fire; a freshly-listed instrument triggering on
  clamped-window indicators is a real bug class, not a hypothetical.
- **Forming bars are not bars.** The last (still-forming) candle must be
  dropped before indicator computation; including it changes every
  indicator and diverges from every harness that used closed bars.
- **Band classification uses the previous completed day.** Classifying by
  the signal day's own (incomplete) volume is look-ahead.
