"""Phase 0 smoke tests: versions, import, Nautilus spike."""

import importlib.util
from pathlib import Path

import pytest

import quant_lab


def test_package_imports_and_live_trading_disabled():
    assert quant_lab.__version__ == "0.23.0"
    assert quant_lab.LIVE_TRADING_ENABLED is False


def test_nautilus_version_pinned():
    nt = pytest.importorskip("nautilus_trader")
    assert nt.__version__ == "2.0.0rc10"


def test_nautilus_spike_backtest():
    pytest.importorskip("nautilus_trader")
    pytest.importorskip("pandas")
    script = Path(__file__).resolve().parents[1] / "scripts" / "nautilus_spike.py"
    spec = importlib.util.spec_from_file_location("nautilus_spike", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main() == 0
