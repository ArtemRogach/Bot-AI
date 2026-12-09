"""Проверка MTF-сводки и парсеров funding/OI: python tests/test_mtf.py"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot.advanced_metrics import _mtf_alignment, _parse_funding, _parse_oi

now = int(time.time() * 1000); H = 3600 * 1000

def test_alignment():
    assert _mtf_alignment({t: {"ema_trend": "BULLISH"} for t in ("1h", "4h", "1d")}) == "ALIGNED_BULL"
    assert _mtf_alignment({t: {"ema_trend": "BEARISH"} for t in ("1h", "4h", "1d")}) == "ALIGNED_BEAR"
    assert _mtf_alignment({"1h": {"ema_trend": "BEARISH"}, "4h": {"ema_trend": "BULLISH"}, "1d": {"ema_trend": "BULLISH"}}) == "MIXED_BULL"
    assert _mtf_alignment({"1h": {}, "4h": {}, "1d": {}}) == "UNKNOWN"

def test_funding():
    items = [{"fundingRateTimestamp": str(now - (72 - 8 * k) * H), "fundingRate": str(r)}
             for k, r in enumerate([1e-4, 1e-4, -1e-4, -1e-4, 1e-4, 1e-4, -1e-4, -1e-4, 1e-4])]
    a24, a72, flips = _parse_funding(items, now)
    assert flips == 4 and a24 is not None and a72 is not None
    assert _parse_funding([], now) == (None, None, None)

def test_oi():
    items = [{"timestamp": str(now - (72 - k) * H), "openInterest": str(100 * 1.01 ** k)} for k in range(73)]
    d24, d72 = _parse_oi(items, now)
    assert 20 < d24 < 35 and 90 < d72 < 115
    assert _parse_oi([], now) == (None, None)

if __name__ == "__main__":
    for fn in (test_alignment, test_funding, test_oi):
        fn(); print("OK", fn.__name__)
    print("ALL TESTS PASSED")