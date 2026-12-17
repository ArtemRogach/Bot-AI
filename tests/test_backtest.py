"""Офлайн-тесты ядра бэктеста: выходы, метрики, пагинация, кэш, отсутствие lookahead."""
import asyncio
import math
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

import bot.backtest as bt

CFG = dict(trend=False, stop=None, tp=None, invert=False)


def _rec(**kw):
    base = dict(ts=0, entry=100.0, atr_pct=2.0, rsi=25.0, base_dir=1, trend_bull=True,
                delta=6.0, slope_atr=0.3, adx=18.0,
                horizons={24: dict(exit=105.0, max_h=110.0, min_l=99.0)})
    base.update(kw)
    return base


def test_variant_plain_long():
    assert bt.variant_ret(_rec(), 24, CFG) == pytest.approx(5.0)


def test_variant_stop_not_hit():
    assert bt.variant_ret(_rec(), 24, {**CFG, "stop": 2.0}) == pytest.approx(5.0)


def test_variant_stop_hit():
    r = _rec(horizons={24: dict(exit=105.0, max_h=110.0, min_l=90.0)})
    assert bt.variant_ret(r, 24, {**CFG, "stop": 2.0}) == pytest.approx(-4.0)


def test_variant_stop_before_tp():
    """Стоп и TP задеты внутри горизонта -> консервативно стоп первым."""
    r = _rec(horizons={24: dict(exit=105.0, max_h=130.0, min_l=90.0)})
    assert bt.variant_ret(r, 24, {**CFG, "stop": 2.0, "tp": 2.0}) == pytest.approx(-4.0)


def test_variant_short_stop():
    r = _rec(base_dir=-1, horizons={24: dict(exit=95.0, max_h=105.0, min_l=90.0)})
    assert bt.variant_ret(r, 24, {**CFG, "stop": 2.0}) == pytest.approx(-4.0)


def test_variant_invert_and_trend():
    assert bt.variant_ret(_rec(), 24, {**CFG, "invert": True}) == pytest.approx(-5.0)
    assert bt.variant_ret(_rec(trend_bull=False), 24, {**CFG, "trend": True}) is None
    assert bt.variant_ret(_rec(base_dir=-1, trend_bull=True), 24, {**CFG, "trend": True}) is None


def test_metrics_expectancy():
    m = bt.metrics([1.0, -1.0, 2.0, None], cost=0.1)
    assert m["n"] == 3 and m["hits"] == 2
    assert m["expectancy"] == pytest.approx(0.567, abs=1e-3)


def test_kline_pages_cover_window():
    I = bt.INTERVAL_MS
    pages = bt._kline_pages(0, 2190 * I - 1)
    assert len(pages) == 3
    assert pages[0][0] == 0 and pages[-1][1] == 2190 * I - 1
    for s, e in pages:
        assert e - s + 1 <= 1000 * I
    for (_, e1), (s2, _) in zip(pages, pages[1:]):
        assert s2 == e1 + 1


def test_trim_unclosed():
    I = bt.INTERVAL_MS
    now = 1000 * I + 12_345
    df = pd.DataFrame({"ts": [997 * I, 998 * I, 999 * I, 1000 * I]})
    out = bt._trim_unclosed(df, now)
    assert int(out["ts"].iloc[-1]) == 999 * I


def _synthetic_df(n_base=80, n_rally=25, ts0=None):
    I = bt.INTERVAL_MS
    if ts0 is None:
        ts0 = 1_600_000_000_000 // I * I
    prices, p = [], 100.0
    for i in range(n_base):
        p += 0.01 if i % 2 else -0.01
        prices.append(p)
    for _ in range(n_rally):
        p *= 1.01
        prices.append(p)
    return pd.DataFrame([dict(ts=ts0 + i * I, o=c, h=c * 1.002, l=c * 0.998, c=c, v=200_000.0)
                         for i, c in enumerate(prices)])


def test_signals_features_and_no_lookahead():
    df = _synthetic_df()
    sig = bt.signals_from_df(df, min_turnover=1e6, horizons=(4, 24))
    assert sig, "ожидались сигналы на синтетическом ралли"
    r = sig[0]
    assert r["base_dir"] == -1 and r["rsi"] > 70
    assert r["slope_atr"] is not None and r["slope_atr"] >= 0
    assert r["adx"] is None or math.isfinite(r["adx"])
    # фичи сигнала не зависят от будущих баров: префикс до горизонта даёт те же значения
    i = next(k for k in range(len(df)) if int(df["ts"].iloc[k]) == r["ts"])
    sig2 = bt.signals_from_df(df.iloc[: i + 7].copy(), min_turnover=1e6, horizons=(4, 24))
    r2 = next(x for x in sig2 if x["ts"] == r["ts"])
    for k in ("entry", "rsi", "atr_pct", "delta", "slope_atr", "adx"):
        if r[k] is None:
            assert r2[k] is None
        else:
            assert r2[k] == pytest.approx(r[k])
    assert r2["horizons"][24]["exit"] == pytest.approx(r["horizons"][24]["exit"])


def test_load_klines_incremental(tmp_path, monkeypatch):
    monkeypatch.setattr(bt, "DB", tmp_path / "bt.db")
    bt.init_db()
    I = bt.INTERVAL_MS
    now_ms = int(time.time() * 1000)
    last_closed = now_ms // I * I - I
    start_ms = now_ms - 90 * 86400 * 1000
    old_iso = (datetime.now(timezone.utc) - timedelta(hours=8)).isoformat()
    bars = [("TESTUSDT", last_closed - k * I, 1.0, 1.1, 0.9, 1.0, 1e6, old_iso) for k in range(300, 0, -1)]
    with closing(bt._conn()) as c, c:
        c.executemany("INSERT INTO kline_cache(symbol,ts,o,h,l,c,v,fetched_at) VALUES(?,?,?,?,?,?,?,?)", bars)
        c.execute("INSERT INTO kline_meta(symbol,start_ms,fetched_at) VALUES(?,?,?)", ("TESTUSDT", start_ms, old_iso))
    calls = []

    async def fake_fetch(cl, symbol, s, e):
        calls.append((s, e))
        return [("TESTUSDT", last_closed, 1.0, 1.1, 0.9, 1.05, 1e6)]

    monkeypatch.setattr(bt, "_fetch_pages", fake_fetch)
    df = asyncio.run(bt.load_klines(None, "TESTUSDT", 90))
    assert len(calls) == 1 and calls[0][0] == last_closed - I + 1  # добор только хвоста
    assert int(df["ts"].iloc[-1]) == last_closed


def test_run_backtest_persistence(tmp_path, monkeypatch):
    monkeypatch.setattr(bt, "DB", tmp_path / "bt.db")
    I = bt.INTERVAL_MS
    now_ms = int(time.time() * 1000)
    last_closed = now_ms // I * I - I
    ts0 = last_closed - 104 * I

    async def fake_universe(top_n):
        return ["AAAUSDT", "BBBUSDT"]

    async def fake_fetch(cl, symbol, s, e):
        df = _synthetic_df(ts0=ts0)
        return [(symbol, int(r.ts), r.o, r.h, r.l, r.c, r.v) for r in df.itertuples()]

    monkeypatch.setattr(bt, "universe", fake_universe)
    monkeypatch.setattr(bt, "_fetch_pages", fake_fetch)
    res = asyncio.run(bt.run_backtest(days=90, train_days=60, variants=["V0"], horizons=(4, 24)))
    assert res["universe"] == 2 and res["signals"] > 0
    assert ("V0", 24, "val") in res["results"] or ("V0", 24, "train") in res["results"]
    with closing(bt._conn()) as c:
        nf = c.execute("select count(*) from signal_features").fetchone()[0]
        no = c.execute("select count(*) from signal_outcomes").fetchone()[0]
        assert nf == res["signals"] and no > 0
        assert c.execute("select count(*) from signal_features where slope_atr is not null").fetchone()[0] == nf