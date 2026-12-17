"""Бэктест сканера на истории: walk-forward сигналы + варианты фильтров/выходов.

Universe: символы с медианным суточным оборотом за окно >= min_median_turnover
(медиана устойчива к всплескам последние дни). Дополнительно per-bar фильтр
min_turnover гарантирует ликвидность в момент сигнала.

Хранение: data/backtest.db
  kline_cache      — 4h OHLCV; окно = max(days) за все прогоны; инкрементальный добор
  kline_meta       — покрытие окна per-symbol (start_ms, fetched_at)
  signal_features  — снапшот фичей на баре сигнала (последние 10 прогонов)
  signal_outcomes  — исходы по горизонтам (последние 10 прогонов)
  backtest_results — агрегаты (последние 10 прогонов)
"""
import asyncio
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pandas as pd
import ta

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "backtest.db"
BYBIT = "https://api.bybit.com/v5"
INTERVAL_MS = 240 * 60 * 1000
KLINE_LIMIT = 1000
CACHE_TTL_DAYS = 7  # совместимость: гигиена файла целиком — в scripts/prune_data.py

VARIANTS = {
    "V0": dict(trend=False, stop=None, tp=None, invert=False),
    "V1": dict(trend=True, stop=None, tp=None, invert=False),
    "V2": dict(trend=False, stop=1.0, tp=None, invert=False),
    "V2b": dict(trend=False, stop=2.0, tp=None, invert=False),
    "V3": dict(trend=False, stop=None, tp=2.0, invert=False),
    "V4": dict(trend=False, stop=None, tp=None, invert=True),
    "V1+V2": dict(trend=True, stop=1.0, tp=None, invert=False),
}


def _conn():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB), timeout=30)
    c.execute("PRAGMA journal_mode=WAL;")
    c.execute("PRAGMA journal_size_limit=8388608;")
    return c


def init_db():
    with closing(_conn()) as c, c:
        c.execute("""CREATE TABLE IF NOT EXISTS kline_cache(
            symbol TEXT, ts INTEGER, o REAL, h REAL, l REAL, c REAL, v REAL,
            fetched_at TEXT, PRIMARY KEY(symbol, ts))""")
        c.execute("""CREATE TABLE IF NOT EXISTS kline_meta(
            symbol TEXT PRIMARY KEY, start_ms INTEGER, fetched_at TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS backtest_results(
            run_id TEXT, variant TEXT, horizon INTEGER, split TEXT,
            n INTEGER, hits INTEGER, avg_win REAL, avg_loss REAL, expectancy REAL,
            created_at TEXT, PRIMARY KEY(run_id, variant, horizon, split))""")
        c.execute("""CREATE TABLE IF NOT EXISTS signal_features(
            run_id TEXT, symbol TEXT, ts INTEGER, side INTEGER, rsi REAL, atr_pct REAL,
            delta REAL, slope_atr REAL, adx REAL, trend_bull INTEGER,
            PRIMARY KEY(run_id, symbol, ts))""")
        c.execute("""CREATE TABLE IF NOT EXISTS signal_outcomes(
            run_id TEXT, symbol TEXT, ts INTEGER, horizon INTEGER,
            exit REAL, max_h REAL, min_l REAL,
            PRIMARY KEY(run_id, symbol, ts, horizon))""")
        c.execute("CREATE TABLE IF NOT EXISTS backtest_meta(key TEXT PRIMARY KEY, value TEXT)")


async def universe(top_n):
    async with httpx.AsyncClient(timeout=20) as cl:
        r = await cl.get(f"{BYBIT}/market/tickers", params={"category": "linear"})
    lst = [x for x in (r.json().get("result", {}).get("list", []) or []) if x.get("symbol", "").endswith("USDT")]
    lst.sort(key=lambda x: float(x.get("turnover24h", 0) or 0), reverse=True)
    return [x["symbol"] for x in lst[:top_n]]


def median_daily_turnover(df):
    if df is None or df.empty:
        return 0.0
    daily = df.assign(day=df["ts"] // 86400000).groupby("day")["v"].sum()
    return float(daily.median())


def _kline_pages(start_ms, end_ms, interval_ms=INTERVAL_MS, limit=KLINE_LIMIT):
    """Сегменты окна по <= limit баров в каждом.

    Явные start/end на страницу делают загрузку независимой от того, какой край
    диапазона обрезает API при переполнении (поведение не документировано).
    """
    span = limit * interval_ms
    pages = []
    s = start_ms
    while s < end_ms:
        e = min(s + span - 1, end_ms)
        pages.append((s, e))
        s = e + 1
    return pages


async def _fetch_pages(cl, symbol, start_ms, end_ms):
    """Загружает сегменты окна, дедуплицирует по ts. retry x3 с backoff."""
    out = {}
    for s, e in _kline_pages(start_ms, end_ms):
        for attempt in range(3):
            try:
                r = await cl.get(f"{BYBIT}/market/kline", params={
                    "category": "linear", "symbol": symbol, "interval": "240",
                    "startTime": s, "endTime": e, "limit": KLINE_LIMIT})
                j = r.json()
                if j.get("retCode") != 0:
                    raise RuntimeError(f"retCode {j.get('retCode')}: {j.get('retMsg')}")
                for x in j.get("result", {}).get("list", []) or []:
                    ts = int(x[0])
                    out[ts] = (symbol, ts, float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[6]))
                break
            except Exception as ex:
                if attempt == 2:
                    print(f"  ! {symbol}: сегмент не загружен ({ex})", flush=True)
                else:
                    await asyncio.sleep(0.5 * (attempt + 1))
        await asyncio.sleep(0.03)
    return sorted(out.values(), key=lambda r: r[1])


def _trim_unclosed(df, now_ms):
    """Отбрасывает незакрытую последнюю свечу (паритет со сканером)."""
    if df is None or df.empty:
        return df
    open_start = now_ms // INTERVAL_MS * INTERVAL_MS
    if int(df["ts"].iloc[-1]) >= open_start:
        return df.iloc[:-1].copy()
    return df


def _cached_df(symbol, start_ms, now_ms):
    with closing(_conn()) as c:
        rows = c.execute("select ts,o,h,l,c,v from kline_cache where symbol=? and ts>=? order by ts",
                         (symbol, start_ms)).fetchall()
    if not rows:
        return None
    return _trim_unclosed(pd.DataFrame(rows, columns=["ts", "o", "h", "l", "c", "v"]), now_ms)


async def load_klines(cl, symbol, days, force=False):
    """Кэш с покрытием окна + инкрементальный добор.

    covered: kline_meta.start_ms <= запрошенного старта (окно запрашивали целиком;
    молодых листингов с короткой историей это не заставляет перекачиваться).
    fresh:   есть последний закрытый бар. recent: добор был < 6ч назад (делистнутые
    не дёргаем каждый прогон). Иначе догружаем только голову/хвост, не всё окно.
    """
    now_ms = int(time.time() * 1000)
    start_ms = now_ms - days * 86400 * 1000
    last_closed = now_ms // INTERVAL_MS * INTERVAL_MS - INTERVAL_MS
    with closing(_conn()) as c:
        meta = c.execute("select start_ms,fetched_at from kline_meta where symbol=?", (symbol,)).fetchone()
        max_ts = c.execute("select max(ts) from kline_cache where symbol=?", (symbol,)).fetchone()[0]
    if meta and not force:
        covered = meta[0] <= start_ms + INTERVAL_MS
        fresh = max_ts is not None and max_ts >= last_closed
        recent = (time.time() - datetime.fromisoformat(meta[1]).timestamp()) < 6 * 3600
        if covered and (fresh or recent):
            return _cached_df(symbol, start_ms, now_ms)
    segs = []
    if meta and max_ts is not None and not force:
        if start_ms + INTERVAL_MS < meta[0]:
            segs.append((start_ms, meta[0] - 1))       # расширение окна вглубь
        if max_ts < last_closed:
            segs.append((max_ts + 1, now_ms))          # добор новых баров
    else:
        segs.append((start_ms, now_ms))
    recs = []
    for s, e in segs:
        if s < e:
            recs.extend(await _fetch_pages(cl, symbol, s, e))
    now_iso = datetime.now(timezone.utc).isoformat()
    with closing(_conn()) as c, c:
        if recs:
            c.executemany("INSERT OR REPLACE INTO kline_cache(symbol,ts,o,h,l,c,v,fetched_at) VALUES(?,?,?,?,?,?,?,?)",
                          [r + (now_iso,) for r in recs])
        new_start = min(start_ms, meta[0]) if meta else start_ms
        c.execute("INSERT OR REPLACE INTO kline_meta(symbol,start_ms,fetched_at) VALUES(?,?,?)",
                  (symbol, new_start, now_iso))
        c.execute("update kline_cache set fetched_at=? where symbol=?", (now_iso, symbol))
    return _cached_df(symbol, start_ms, now_ms)


def signals_from_df(df, min_turnover=1e6, min_delta=5.0, upper=70, lower=30, horizons=(4, 24)):
    if df is None or len(df) < 80:
        return []
    c, h, l, v = df["c"], df["h"], df["l"], df["v"]
    rsi = ta.momentum.RSIIndicator(c, window=14).rsi()
    atr = ta.volatility.AverageTrueRange(h, l, c, window=14).average_true_range()
    ema = ta.trend.EMAIndicator(c, window=50).ema_indicator()
    adx = ta.trend.ADXIndicator(h, l, c, window=14).adx()
    bars = sorted({hb // 4 for hb in horizons})
    max_bars = max(bars)
    out = []
    n = len(df)
    for i in range(60, n - max_bars):
        if pd.isna(rsi.iloc[i]) or pd.isna(atr.iloc[i]) or pd.isna(ema.iloc[i]):
            continue
        if atr.iloc[i] <= 0:
            continue
        if v.iloc[i - 5:i + 1].sum() < min_turnover:
            continue
        delta = (c.iloc[i] / c.iloc[i - 6] - 1) * 100
        if abs(delta) < min_delta:
            continue
        r = rsi.iloc[i]
        if r > upper:
            base_dir = -1
        elif r < lower:
            base_dir = 1
        else:
            continue
        entry = c.iloc[i]
        slope_atr = abs(ema.iloc[i] - ema.iloc[i - 6]) / atr.iloc[i]
        rec = dict(ts=int(df["ts"].iloc[i]), entry=entry, atr_pct=atr.iloc[i] / entry * 100,
                   rsi=float(r), base_dir=base_dir, trend_bull=bool(ema.iloc[i] > ema.iloc[i - 6]),
                   delta=float(delta), slope_atr=float(slope_atr),
                   adx=float(adx.iloc[i]) if not pd.isna(adx.iloc[i]) else None,
                   horizons={})
        for hb in bars:
            j = i + hb
            if j >= n:
                continue
            rec["horizons"][hb * 4] = dict(exit=c.iloc[j], max_h=h.iloc[i + 1:j + 1].max(), min_l=l.iloc[i + 1:j + 1].min())
        out.append(rec)
    return out


def variant_ret(rec, h, cfg):
    hz = rec["horizons"].get(h)
    if not hz:
        return None
    d = rec["base_dir"] * (-1 if cfg["invert"] else 1)
    if cfg["trend"]:
        if d == -1 and rec["trend_bull"]:
            return None
        if d == 1 and not rec["trend_bull"]:
            return None
    entry, atr_pct = rec["entry"], rec["atr_pct"]
    if d == 1:
        adverse = (1 - hz["min_l"] / entry) * 100
        favorable = (hz["max_h"] / entry - 1) * 100
    else:
        adverse = (hz["max_h"] / entry - 1) * 100
        favorable = (1 - hz["min_l"] / entry) * 100
    # Если внутри горизонта задеты и стоп, и TP — консервативно считаем стоп первым.
    if cfg["stop"] is not None and adverse >= cfg["stop"] * atr_pct:
        return -cfg["stop"] * atr_pct
    if cfg["tp"] is not None and favorable >= cfg["tp"] * atr_pct:
        return cfg["tp"] * atr_pct
    return d * (hz["exit"] / entry - 1) * 100


def metrics(rets, cost=0.1):
    rets = [r for r in rets if r is not None]
    if not rets:
        return None
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    n, hits = len(rets), len(wins)
    aw = sum(wins) / len(wins) if wins else 0.0
    al = sum(losses) / len(losses) if losses else 0.0
    exp = (hits / n) * aw + ((n - hits) / n) * al - cost
    return dict(n=n, hits=hits, avg_win=round(aw, 3), avg_loss=round(al, 3), expectancy=round(exp, 3))


async def run_backtest(symbols=0, days=90, variants=None, horizons=(4, 24), train_days=60,
                       use_cache=True, min_median_turnover=1e6, min_turnover=1e6, cost=0.1):
    init_db()
    variants = variants or list(VARIANTS)
    cutoff_train = time.time() - (days - train_days) * 86400
    all_sig = []
    data = {}
    async with httpx.AsyncClient(timeout=30) as cl:
        syms = await universe(10**6) if min_median_turnover > 0 else await universe(symbols or 100)
        for idx, s in enumerate(syms, 1):
            df = await load_klines(cl, s, days, force=not use_cache)
            if df is not None:
                data[s] = df
            if idx % 100 == 0:
                print(f"  loaded {idx}/{len(syms)} symbols...", flush=True)
    if min_median_turnover > 0:
        meds = {s: median_daily_turnover(df) for s, df in data.items()}
        uni = [s for s, m in sorted(meds.items(), key=lambda x: -x[1]) if m >= min_median_turnover]
        if symbols:
            uni = uni[:symbols]
    else:
        uni = list(data)
    for s in uni:
        for rec in signals_from_df(data[s], min_turnover=min_turnover, horizons=horizons):
            rec["symbol"] = s
            all_sig.append(rec)

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    results = {}
    with closing(_conn()) as c, c:
        for rec in all_sig:
            c.execute("INSERT OR REPLACE INTO signal_features(run_id,symbol,ts,side,rsi,atr_pct,delta,slope_atr,adx,trend_bull)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (run_id, rec["symbol"], rec["ts"], rec["base_dir"], rec["rsi"], rec["atr_pct"],
                       rec["delta"], rec["slope_atr"], rec["adx"], int(rec["trend_bull"])))
            for h, hz in rec["horizons"].items():
                c.execute("INSERT OR REPLACE INTO signal_outcomes(run_id,symbol,ts,horizon,exit,max_h,min_l)"
                          " VALUES(?,?,?,?,?,?,?)",
                          (run_id, rec["symbol"], rec["ts"], h, hz["exit"], hz["max_h"], hz["min_l"]))
        for v in variants:
            cfg = VARIANTS[v]
            for h in horizons:
                buckets = {"train": [], "val": [], "all": []}
                for rec in all_sig:
                    r = variant_ret(rec, h, cfg)
                    if r is None:
                        continue
                    buckets["all"].append(r)
                    (buckets["train"] if rec["ts"] / 1000 < cutoff_train else buckets["val"]).append(r)
                for split, rets in buckets.items():
                    m = metrics(rets, cost)
                    if not m:
                        continue
                    results[(v, h, split)] = m
                    c.execute("INSERT OR REPLACE INTO backtest_results(run_id,variant,horizon,split,n,hits,avg_win,avg_loss,expectancy,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                              (run_id, v, h, split, m["n"], m["hits"], m["avg_win"], m["avg_loss"], m["expectancy"],
                               datetime.now(timezone.utc).isoformat()))
        keep = [r[0] for r in c.execute("select distinct run_id from backtest_results order by run_id desc limit 10")]
        if keep:
            ph = ",".join("?" * len(keep))
            c.execute(f"delete from signal_features where run_id not in ({ph})", keep)
            c.execute(f"delete from signal_outcomes where run_id not in ({ph})", keep)
        prev = c.execute("select value from backtest_meta where key='max_days'").fetchone()
        max_days = max(days, int(prev[0]) if prev else 0)
        c.execute("INSERT OR REPLACE INTO backtest_meta(key,value) VALUES('max_days',?)", (str(max_days),))
        c.execute("delete from kline_cache where ts < ?", (int((time.time() - max_days * 86400) * 1000),))
        c.execute("delete from backtest_results where run_id not in (select distinct run_id from backtest_results order by run_id desc limit 10)")
    return {"run_id": run_id, "signals": len(all_sig), "universe": len(uni), "results": results}