"""quant_lab: local-first, risk-controlled quant research / paper trading.

Safety invariant: live trading is disabled by default and cannot be enabled
by any module in this package during Phases 0-7. See docs/RISK_AND_SECURITY.md.
"""

__version__ = "0.23.0"
__all__ = ["__version__", "LIVE_TRADING_ENABLED"]

# Hard gate: never set True in this codebase without the Phase 8 release
# process documented in docs/IMPLEMENTATION_ROADMAP.md.
LIVE_TRADING_ENABLED = False
