"""Оценка hit-rate сигналов из журнала.
Запуск: python scripts/evaluate_signals.py [--horizons 4,24] [--source all|scanner|agent]
"""
import argparse
import asyncio
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "signals.db"
BYBIT = "https://api.bybit.com/v5"
DIR = {"LONG": 1, "SHORT": -1, "RSI_OVERSOLD": 1, "RSI_OVERBOUGHT": -1}


def norm(symbol):
    s = symbol.upper()
    return s if s.endswith("USDT") else s + "USDT"


def conf_bin(c):
    if c is None:
        return None
    if c < 40:
        return "conf 0-39"
    if c < 60:
        return "conf 40-59"
    if c < 80:
        return "conf 60-79"
    return "conf 80-100"


async def price_at(client, symbol, ts_ms, horizon_h):
    end = ts_ms + horizon_h * 3600 * 1000
    if end > time.time() * 1000:
        return None  # горизонт ещё не наступил
    r = await client.get(f"{BYBIT}/market/kline", params={
        "category": "linear", "symbol": symbol, "interval": "60",
        "startTime": ts_ms, "endTime": end, "limit": 200})
    lst = r.json().get("result", {}).get("list", []) or []
    if not lst:
        return None
    return float(lst[0][4])  # Bybit: новые сверху -> close на момент end


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--horizons", default="4,24")
    ap.add_argument("--source", default="all", choices=["all", "scanner", "agent"])
    args = ap.parse_args()
    horizons = [int(h) for h in args.horizons.split(",")]

    rows = sqlite3.connect(str(DB)).execute(
        "select ts, source, symbol, price, recommendation, confidence from signals").fetchall()

    stats = {}
    async with httpx.AsyncClient(timeout=15) as client:
        for ts, source, symbol, price, rec, conf in rows:
            if args.source != "all" and source != args.source:
                continue
            d = DIR.get(rec)
            if d is None or not price:
                continue
            ts_ms = int(datetime.fromisoformat(ts).timestamp() * 1000)
            for h in horizons:
                p = await price_at(client, norm(symbol), ts_ms, h)
                await asyncio.sleep(0.1)  # pacing против rate limit
                if p is None:
                    continue
                ret = (p / price - 1) * 100
                hit = (ret > 0) if d == 1 else (ret < 0)
                groups = [rec]
                if source == "agent":
                    b = conf_bin(conf)
                    if b:
                        groups.append(b)
                for g in groups:
                    s = stats.setdefault((g, h), [0, 0])
                    s[0] += int(hit)
                    s[1] += 1

    print(f"{'group':<18}{'horizon':>8}{'hits':>6}{'n':>6}{'hit-rate':>10}")
    for (g, h), (hits, n) in sorted(stats.items()):
        print(f"{g:<18}{h:>7}h{hits:>6}{n:>6}{hits / n * 100:>9.1f}%")
    if not stats:
        print("Нет сигналов, достигших горизонт (или журнал пуст). Попробуйте --horizons 1,2.")


if __name__ == "__main__":
    asyncio.run(main())