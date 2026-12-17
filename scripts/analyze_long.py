"""Long-only (oversold) mean-reversion: funding + выходы, дедуп, train/val + CI.

Офлайн по data/backtest.db (signal_features side=1 + signal_outcomes + kline_cache
+ funding_cache). Funding начисляется ТОЧНО для удержания до горизонта (3 сеттлмента).
Сетка выходов — по цене (MAE/MFE); funding для ранних выходов не домножается (оговорка).
Запуск: python scripts/analyze_long.py [--run-id ID] [--horizon 24] [--days 365 --train 245]
"""
import argparse
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "backtest.db"
INTERVAL_MS = 240 * 60 * 1000
STOPS = [None, 2.0, 3.0, 4.0]
TPS = [None, 1.0, 1.5, 2.0, 3.0]

ap = argparse.ArgumentParser(description="Long-only oversold analysis with funding (offline)")
ap.add_argument("--run-id", default=None)
ap.add_argument("--horizon", type=int, default=24)
ap.add_argument("--days", type=int, default=365)
ap.add_argument("--train", type=int, default=245)
ap.add_argument("--cost", type=float, default=0.1)
ap.add_argument("--bootstrap", type=int, default=2000)
ap.add_argument("--seed", type=int, default=7)
a = ap.parse_args()

if not DB.exists():
    sys.exit("data/backtest.db not found")

with closing(sqlite3.connect(str(DB))) as c:
    run_id = a.run_id or c.execute(
        "select run_id from backtest_results order by run_id desc limit 1").fetchone()[0]
    df = pd.read_sql_query(
        """select f.symbol, f.ts, f.atr_pct, f.rsi, f.delta, f.slope_atr, f.adx,
                  o.exit, o.max_h, o.min_l, k.c as entry
           from signal_features f
           join signal_outcomes o
             on o.run_id=f.run_id and o.symbol=f.symbol and o.ts=f.ts and o.horizon=?
           join kline_cache k on k.symbol=f.symbol and k.ts=f.ts
           where f.run_id=? and f.side=1""", c, params=(a.horizon, run_id))
    fund = {}
    for sym in df.symbol.unique():
        rows = c.execute("select ts,rate from funding_cache where symbol=? order by ts", (sym,)).fetchall()
        if rows:
            fund[sym] = (np.array([r[0] for r in rows]), np.array([r[1] for r in rows]))

if df.empty:
    sys.exit(f"no long signals for run {run_id}")

run_epoch = datetime.strptime(run_id, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp()
cutoff_ms = (run_epoch - (a.days - a.train) * 86400) * 1000
df["split"] = np.where(df.ts < cutoff_ms, "train", "val")
df["day"] = df.ts // 86400000
df["month"] = pd.to_datetime(df.ts, unit="ms", utc=True).dt.strftime("%Y-%m")

entry = df.entry.to_numpy()
atr = df.atr_pct.to_numpy()
adverse = (1 - df.min_l.to_numpy() / entry) * 100
favorable = (df.max_h.to_numpy() / entry - 1) * 100
df["ret_price"] = (df.exit.to_numpy() / entry - 1) * 100

# funding за удержание до горизонта: сеттлменты в (entry_time, exit_time]
entry_time = df.ts.to_numpy() + INTERVAL_MS
exit_time = entry_time + a.horizon * 3600 * 1000
fpnl = np.zeros(len(df))
cov = np.zeros(len(df), bool)
for i, sym in enumerate(df.symbol):
    if sym in fund:
        ts, rate = fund[sym]
        lo = np.searchsorted(ts, entry_time[i], side="right")
        hi = np.searchsorted(ts, exit_time[i], side="right")
        fpnl[i] = -float(rate[lo:hi].sum()) * 100  # лонг платит при +funding
        cov[i] = True
df["fund"] = fpnl
df["fund_cov"] = cov
df["ret_total"] = df.ret_price + df.fund

# дедуп: event = первый бар эпизода; cd24 = не чаще 24ч на символ
df = df.sort_values(["symbol", "ts"]).reset_index(drop=True)
prev_ts = df.groupby("symbol").ts.shift(1)
df["event"] = prev_ts.isna() | (df.ts - prev_ts > INTERVAL_MS)
take = np.zeros(len(df), bool)
last = {}
for i, (sym, ts) in enumerate(zip(df.symbol, df.ts)):
    if sym not in last or ts - last[sym] >= 24 * 3600 * 1000:
        take[i] = True
        last[sym] = ts
df["cd24"] = take


def m(r):
    r = np.asarray(r, float)
    if len(r) == 0:
        return 0, float("nan"), float("nan")
    return len(r), (r > 0).mean() * 100, r.mean() - a.cost


def boot_ci(sub, col):
    days = [g[col].to_numpy() for _, g in sub.groupby("day")]
    if len(days) < 5:
        return (float("nan"),) * 3, len(days)
    rng = np.random.default_rng(a.seed)
    nd = len(days)
    out = np.empty(a.bootstrap)
    for b in range(a.bootstrap):
        idx = rng.integers(0, nd, nd)
        out[b] = np.concatenate([days[i] for i in idx]).mean() - a.cost
    return tuple(np.percentile(out, [5, 50, 95])), nd


print(f"run={run_id} LONG h={a.horizon} cost={a.cost} signals={len(df)} symbols={df.symbol.nunique()}")
print(f"cutoff={datetime.fromtimestamp(cutoff_ms/1000, timezone.utc):%Y-%m-%d} "
      f"funding_coverage={cov.mean()*100:.1f}pct")

print("\n== A. Funding per 24h hold (long, received +) ==")
fc = df.fund[cov]
if len(fc):
    print(f"mean={fc.mean():+.3f} median={np.median(fc):+.3f} "
          f"p10={np.percentile(fc,10):+.3f} p90={np.percentile(fc,90):+.3f} "
          f"share_positive={(fc>0).mean()*100:.0f}pct")

ev = df[df.event]
print("\n== B. Headline LONG hold-24h (event-dedup): price / funding / total ==")
print(f"{'split':<8}{'n':>7}{'hit%':>8}{'price':>9}{'fund':>9}{'total':>9}")
for split in ("train", "val", "all"):
    sub = ev if split == "all" else ev[ev.split == split]
    n, hit, ep = m(sub.ret_price)
    ef = sub.fund.mean()
    _, _, et = m(sub.ret_total)
    print(f"{split:<8}{n:>7}{hit:>8.1f}{ep:>9.2f}{ef:>9.2f}{et:>9.2f}")
print("state (без дедупа, для справки):")
for split in ("train", "val"):
    sub = df[df.split == split]
    n, hit, et = m(sub.ret_total)
    print(f"  {split:<6}{n:>7}{hit:>8.1f} total={et:+.2f}")

print("\n== C. Exit grid (event, PRICE exp; funding не домножен) ==")
print(f"{'stop':>6}{'tp':>6}{'n_tr':>7}{'tr_exp':>8}{'n_va':>7}{'val_exp':>8}{'early%':>8}")
grid = []
for s in STOPS:
    for t in TPS:
        r = df.ret_price.to_numpy().copy()
        stop_hit = adverse >= s * atr if s is not None else np.zeros(len(df), bool)
        tp_hit = favorable >= t * atr if t is not None else np.zeros(len(df), bool)
        if s is not None:
            r[stop_hit] = -(s * atr)[stop_hit]
        if t is not None:
            hit = tp_hit & ~stop_hit
            r[hit] = (t * atr)[hit]
        early = stop_hit | tp_hit
        tmp = df.assign(r=r, early=early)
        tmp = tmp[tmp.event]
        ntr, _, etr = m(tmp[tmp.split == "train"].r)
        nva, _, eva = m(tmp[tmp.split == "val"].r)
        epct = early[tmp.index].mean() * 100 if len(tmp) else float("nan")
        grid.append((s, t, ntr, etr, nva, eva, epct))
        print(f"{str(s):>6}{str(t):>6}{ntr:>7}{etr:>8.2f}{nva:>7}{eva:>8.2f}{epct:>8.1f}")

print("\n== D. Monthly TOTAL exp (event, hold-24h + funding) ==")
print(f"{'month':<10}{'n':>7}{'total':>9}")
for mo, sub in ev.groupby("month"):
    _, _, et = m(sub.ret_total)
    print(f"{mo:<10}{len(sub):>7}{et:>9.2f}")

print("\n== E. Bootstrap CI90 (event, total) ==")
for split in ("train", "val"):
    sub = ev[ev.split == split]
    (lo, med, hi), nd = boot_ci(sub, "ret_total")
    print(f"{split:<6} days={nd:>3} CI90=[{lo:+.2f},{hi:+.2f}] med={med:+.2f}")

print("\n== F. Best exit by TRAIN price exp (n_tr>=300), val confirmation ==")
cand = [g for g in grid if g[2] >= 300]
cand.sort(key=lambda g: -g[3])
for s, t, ntr, etr, nva, eva, epct in cand[:5]:
    print(f"stop={s} tp={t}: train={etr:+.2f} (n={ntr}) val={eva:+.2f} (n={nva}) early={epct:.0f}pct")
print("note: funding точно учтён только в hold-24h (B/D/E); для ранних выходов он меньше.")