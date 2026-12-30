"""strategy-validation-harness — validate a trading rule against measured
costs, on the population it will actually trade, with pre-registered
statistics.

Stdlib-only.  Public surface:

    from validation_harness import simulate, EntryConfig, trade_stats, ...
"""
from .indicators import atr_pct_wilder, rsi_wilder
from .costs import (load_cost_vector, measured_rt_cost_pct,
                    per_side_slippage_pct, build_cost_vector)
from .simulation import (
    EntryConfig, EntryProposal, KnifeGate, RegimeGateConfig, RegimeState,
    band_for_day, entry_indicators, propose_entry, regime_entry_allowed,
    simulate,
)
from .analysis import (
    TradeStats, band_report, break_even_cost_pct, ex_best, format_band_report,
    required_sample_size, shifted_entry_divergence, sign_test_pvalue,
    trade_stats,
)

__version__ = "1.0.0"

__all__ = [
    "atr_pct_wilder", "rsi_wilder",
    "load_cost_vector", "measured_rt_cost_pct", "per_side_slippage_pct",
    "build_cost_vector",
    "EntryConfig", "EntryProposal", "KnifeGate", "RegimeGateConfig",
    "RegimeState", "band_for_day", "entry_indicators", "propose_entry",
    "regime_entry_allowed", "simulate",
    "TradeStats", "band_report", "break_even_cost_pct", "ex_best",
    "format_band_report", "required_sample_size",
    "shifted_entry_divergence", "sign_test_pvalue", "trade_stats",
    "__version__",
]
