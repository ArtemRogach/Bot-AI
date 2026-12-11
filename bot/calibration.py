"""Калибровка: hit-rate + expectancy по журналу -> таблица calibration."""
import asyncio
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "signals.db"
BYBIT = "https://api.bybit.com/v5"
DIR = {"LONG": 1, "SHORT": -1, "RSI_OVERSOLD": 1, "RSI_OVERBOUGHT": -1}
COST_PCT = 0.1  # комиссии+слиппедж round-trip, %


def norm(s):
    s = s.upper()
    return s if s.endswith("USDT") else s + "USDT"


def conf_bin(c):
    if c is None:
        return None
    if c < 40:
        return "conf0-39"
    if c < 60:
        return "conf40-59"
    if c < 80:
        return "conf60-79"
    return "conf80-100"


async def price_at(client, symbol, ts_ms, h):
    end = ts_ms + h * 3600 * 1000
    if end > time.time() * 1000:
        return None
    r = await client.get(f"{BYBIT}/market/kline", params={
        "category": "linear", "symbol": symbol, "interval": "60",
        "startTime": ts_ms, "endTime": end, "limit": 200})
    lst = r.json().get("result", {}).get("list", []) or []
    return float(lst[0][4]) if lst else None


def aggregate(acc):
    out = {}
    for (grp, h), rets in acc.items():
        wins = [r for r, hit in rets if hit]
        losses = [r for r, hit in rets if not hit]
        n, hits = len(rets), len(wins)
        aw = sum(wins) / len(wins) if wins else 0.0
        al = sum(losses) / len(losses) if losses else 0.0
        exp = (hits / n) * aw + ((n - hits) / n) * al - COST_PCT
        out[(grp, h)] = {"n": n, "hits": hits, "avg_win": round(aw, 3),
                         "avg_loss": round(al, 3), "expectancy": round(exp, 3)}
    return out


async def compute(horizons=(4, 24), fetch=price_at):
    if not DB.exists():
        return {}
    with closing(sqlite3.connect(str(DB))) as c:
        c.row_factory = sqlite3.Row
        rows = c.execute("select ts,source,symbol,price,recommendation,confidence from signals").fetchall()
    acc = {}
    async with httpx.AsyncClient(timeout=15) as client:
        for r in rows:
            d = DIR.get(r["recommendation"])
            if d is None or not r["price"]:
                continue
            ts_ms = int(datetime.fromisoformat(r["ts"]).timestamp() * 1000)
            for h in horizons:
                p = await fetch(client, norm(r["symbol"]), ts_ms, h)
                await asyncio.sleep(0.05)
                if p is None:
                    continue
                ret = (p / r["price"] - 1) * 100
                hit = (ret > 0) if d == 1 else (ret < 0)
                grps = [f"{r['source']}:{r['recommendation']}"]
                if r["source"] == "agent":
                    b = conf_bin(r["confidence"])
                    if b:
                        grps.append(f"agent:{b}")
                for g in grps:
                    acc.setdefault((g, h), []).append((ret, hit))
    return aggregate(acc)


def save(stats):
    with closing(sqlite3.connect(str(DB))) as c, c:
        c.execute("""CREATE TABLE IF NOT EXISTS calibration(
            grp TEXT, horizon INTEGER, n INTEGER, hits INTEGER,
            avg_win REAL, avg_loss REAL, expectancy REAL, updated_at TEXT,
            PRIMARY KEY(grp, horizon))""")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for (g, h), s in stats.items():
            c.execute("""INSERT INTO calibration(grp,horizon,n,hits,avg_win,avg_loss,expectancy,updated_at)
                         VALUES(?,?,?,?,?,?,?,?)
                         ON CONFLICT(grp,horizon) DO UPDATE SET
                           n=excluded.n, hits=excluded.hits, avg_win=excluded.avg_win,
                           avg_loss=excluded.avg_loss, expectancy=excluded.expectancy,
                           updated_at=excluded.updated_at""",
                      (g, h, s["n"], s["hits"], s["avg_win"], s["avg_loss"], s["expectancy"], now))


async def run(horizons=(4, 24)):
    stats = await compute(horizons)
    save(stats)
    return stats