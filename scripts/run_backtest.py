"""Бэктест: python scripts/run_backtest.py [flags]
По умолчанию: universe = медианный суточный оборот >= $1M за 90д, все варианты, горизонта 4/24ч, train60/val30.
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot.backtest import DB, VARIANTS, run_backtest

ap = argparse.ArgumentParser()
ap.add_argument("--symbols", type=int, default=0, help="кап числа символов (0 = все прошедшие медиану)")
ap.add_argument("--days", type=int, default=90)
ap.add_argument("--min-median", type=float, default=1e6, help="медианный суточный оборот за окно, USDT")
ap.add_argument("--min-turnover", type=float, default=1e6, help="оборот на баре в момент сигнала, USDT")
ap.add_argument("--variants", default=",".join(VARIANTS))
ap.add_argument("--horizons", default="4,24")
ap.add_argument("--train", type=int, default=60)
ap.add_argument("--cost", type=float, default=0.1, help="комиссии+слиппедж round-trip, %%")
ap.add_argument("--no-cache", action="store_true")
ap.add_argument("--purge", action="store_true")
a = ap.parse_args()

if a.purge:
    if DB.exists():
        DB.unlink()
        print("backtest.db удалён")
    sys.exit(0)

res = asyncio.run(run_backtest(
    symbols=a.symbols, days=a.days, variants=a.variants.split(","),
    horizons=tuple(int(x) for x in a.horizons.split(",")), train_days=a.train,
    use_cache=not a.no_cache, min_median_turnover=a.min_median,
    min_turnover=a.min_turnover, cost=a.cost))

print(f"run={res['run_id']} universe={res['universe']} signals={res['signals']}")
print(f"{'variant':<10}{'h':>4}{'split':>7}{'n':>6}{'hit%':>8}{'exp%':>9}")
for (v, h, split), m in sorted(res["results"].items()):
    if split == "all":
        print(f"{v:<10}{h:>4}{split:>7}{m['n']:>6}{m['hits']/m['n']*100:>7.1f}{m['expectancy']:>9.2f}")
print("\ntrain / validation:")
for (v, h, split), m in sorted(res["results"].items()):
    if split != "all":
        print(f"{v:<10}{h:>4}{split:>7}{m['n']:>6}{m['hits']/m['n']*100:>7.1f}{m['expectancy']:>9.2f}")