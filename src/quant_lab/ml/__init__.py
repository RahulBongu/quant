"""Machine-learning research (ML-H01 recursive learner).

Live trading remains DISABLED regardless of anything in this package.
Models here produce simulation targets only; they can never place
orders. See docs/ATTEMPT2_PROTOCOL.md Appendix B (frozen ML-H01).
"""

from quant_lab import LIVE_TRADING_ENABLED

# Belt-and-braces: importing ML code must never enable live trading.
assert LIVE_TRADING_ENABLED is False

__all__ = ["LIVE_TRADING_ENABLED"]
