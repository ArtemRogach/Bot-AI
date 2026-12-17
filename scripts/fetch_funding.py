"""Тянет историю funding Bybit в data/backtest.db (funding_cache), офлайн-кэш.

Символы: из signal_features прогона --run-id (только side=1, лонги).
Окно: --days + 2д запас. Инкрементально через funding_meta.
Запуск: python scripts/fetch_funding.py [--run-id ID] [--days 365]
"""
import argparse
import asyncio
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "backtest.db"
BYBIT = "https://api.bybit.com/v5"
LIMIT = 200
H8 = 8 * 3600 * 1000

ap = argparse.ArgumentParser(description="Fetch Bybit funding history into backtest.db (offline cache)")
ap.add_argument("--run-id", default=None)
ap.add_argument("--days", type=int, default=365)
a = ap.parse_args()


def _conn():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB), timeout=30)
    c.execute("PRAGMA journal_mode=WAL;")
    c.execute("PRAGMA journal_size_limit=8388608;")
    return c


def init_db():
    with closing(_conn()) as c, c:
        c.execute("""CREATE TABLE IF NOT EXISTS funding_cache(
            symbol TEXT, ts INTEGER, rate REAL, fetched_at TEXT, PRIMARY KEY(symbol, ts))""")
        c.execute("""CREATE TABLE IF NOT EXISTS funding_meta(
            symbol TEXT PRIMARY KEY, start_ms INTEGER, fetched_at TEXT)""")


async def _fetch_range(cl, symbol, s, e, depth=0):
    lst = []
    for attempt in range(3):
        try:
            r = await cl.get(f"{BYBIT}/market/funding/history", params={
                "category": "linear", "symbol": symbol,
                "startTime": s, "endTime": e, "limit": LIMIT})
            j = r.json()
            if j.get("retCode") != 0:
                raise RuntimeError(f"retCode {j.get('retCode')}: {j.get('retMsg')}")
            lst = j.get("result", {}).get("list", []) or []
            break
        except Exception as ex:
            if attempt == 2:
                print(f"  ! {symbol}: funding сегмент не загружен ({ex})", flush=True)
                return []
            await asyncio.sleep(0.5 * (attempt + 1))
    await asyncio.sleep(0.05)
    # упёрлись в лимит -> диапазон мог быть обрезан, дробим пополам
    if len(lst) >= LIMIT and e - s > H8 and depth < 14:
        mid = (s + e) // 2
        left = await _fetch_range(cl, symbol, s, mid, depth + 1)
        right = await _fetch_range(cl, symbol, mid + 1, e, depth + 1)
        return left + right
    return [(symbol, int(x["fundingRateTimestamp"]), float(x["fundingRate"])) for x in lst]


async def fetch_window(cl, symbol, s, e):
    out = {}
    chunk = 60 * 86400 * 1000
    cur = s
    while cur < e:
        ce = min(cur + chunk - 1, e)
        for rec in await _fetch_range(cl, symbol, cur, ce):
            out[rec[1]] = rec
        cur = ce + 1
    return sorted(out.values(), key=lambda r: r[1])


async def load_funding(cl, symbol, days):
    now_ms = int(time.time() * 1000)
    start_ms = now_ms - (days + 2) * 86400 * 1000
    with closing(_conn()) as c:
        meta = c.execute("select start_ms,fetched_at from funding_meta where symbol=?", (symbol,)).fetchone()
        max_ts = c.execute("select max(ts) from funding_cache where symbol=?", (symbol,)).fetchone()[0]
    if meta:
        covered = meta[0] <= start_ms + H8
        recent = (time.time() - datetime.fromisoformat(meta[1]).timestamp()) < 6 * 3600
        fresh = max_ts is not None and max_ts >= now_ms - H8
        if covered and (fresh or recent):
            return 0
    segs = []
    if meta and max_ts is not None:
        if start_ms + H8 < meta[0]:
            segs.append((start_ms, meta[0] - 1))
        if max_ts < now_ms - H8:
            segs.append((max_ts + 1, now_ms))
    else:
        segs.append((start_ms, now_ms))
    recs = []
    for s, e in segs:
        if s < e:
            recs.extend(await fetch_window(cl, symbol, s, e))
    now_iso = datetime.now(timezone.utc).isoformat()
    with closing(_conn()) as c, c:
        if recs:
            c.executemany("INSERT OR REPLACE INTO funding_cache(symbol,ts,rate,fetched_at) VALUES(?,?,?,?)",
                          [r + (now_iso,) for r in recs])
        new_start = min(start_ms, meta[0]) if meta else start_ms
        c.execute("INSERT OR REPLACE INTO funding_meta(symbol,start_ms,fetched_at) VALUES(?,?,?)",
                  (symbol, new_start, now_iso))
    return len(recs)


async def main():
    init_db()
    with closing(_conn()) as c:
        run_id = a.run_id or c.execute(
            "select run_id from backtest_results order by run_id desc limit 1").fetchone()[0]
        syms = [r[0] for r in c.execute(
            "select distinct symbol from signal_features where run_id=? and side=1 order by symbol", (run_id,))]
    if not syms:
        print(f"нет лонг-символов в прогоне {run_id}")
        return
    print(f"run={run_id} long_symbols={len(syms)} days={a.days}")
    total = 0
    async with httpx.AsyncClient(timeout=30) as cl:
        for idx, s in enumerate(syms, 1):
            total += await load_funding(cl, s, a.days)
            if idx % 50 == 0:
                print(f"  funding {idx}/{len(syms)} symbols, records={total}", flush=True)
    print(f"done: {len(syms)} symbols, {total} new funding records")


if __name__ == "__main__":
    asyncio.run(main())