"""
Быстрая проверка детектора дивергенций.
Запуск из корня проекта:  python tests/test_divergence.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np
import pandas as pd

from bot.advanced_metrics import _find_extrema, _detect_price_rsi_divergence


def zigzag(points, n=50):
    """Ломаная по опорным точкам (бар, значение), растянутая на n баров."""
    bars = [p[0] for p in points]
    vals = [p[1] for p in points]
    return np.interp(np.arange(n), bars, vals)


def make_df(closes):
    return pd.DataFrame({"close": np.asarray(closes, dtype=float)})


def test_no_edge_pivots():
    s = pd.Series(np.random.default_rng(42).normal(size=60).cumsum() + 100)
    lo, hi = _find_extrema(s, lookback=5)
    assert not lo.iloc[:5].any() and not lo.iloc[-5:].any()
    assert not hi.iloc[:5].any() and not hi.iloc[-5:].any()


def test_bullish():
    close = zigzag([(0, 100), (10, 90), (20, 100), (30, 85), (40, 95), (49, 96)])
    rsi = pd.Series(np.interp(np.arange(50), [0, 10, 20, 30, 40, 49], [50, 25, 55, 35, 50, 52]))
    assert _detect_price_rsi_divergence(make_df(close), rsi) == "BULLISH"


def test_bearish():
    close = zigzag([(0, 100), (10, 110), (20, 100), (30, 115), (40, 105), (49, 104)])
    rsi = pd.Series(np.interp(np.arange(50), [0, 10, 20, 30, 40, 49], [50, 70, 55, 60, 50, 48]))
    assert _detect_price_rsi_divergence(make_df(close), rsi) == "BEARISH"


def test_no_divergence_control():
    close = zigzag([(0, 100), (10, 110), (20, 100), (30, 115), (40, 105), (49, 104)])
    rsi = pd.Series(np.interp(np.arange(50), [0, 10, 20, 30, 40, 49], [50, 70, 55, 75, 50, 48]))
    assert _detect_price_rsi_divergence(make_df(close), rsi) == "NONE"


def test_monotonic_trend_none():
    close = np.linspace(100, 110, 50)
    rsi = pd.Series(np.linspace(40, 60, 50))
    assert _detect_price_rsi_divergence(make_df(close), rsi) == "NONE"


if __name__ == "__main__":
    for fn in [test_no_edge_pivots, test_bullish, test_bearish,
               test_no_divergence_control, test_monotonic_trend_none]:
        fn()
        print(f"OK {fn.__name__}")
    print("\nALL TESTS PASSED")