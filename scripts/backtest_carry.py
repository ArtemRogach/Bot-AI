"""Funding-carry: spot-hedged single-coin (user) vs market-neutral basket (assistant).

spot: short perp X (lev L) + long spot X, delta-neutral; collect +funding; exit on
funding<thr / flip / maxhold / LIQUIDATION of short. basis=0 v1 (spot=perp price).
basket: top-N +funding short / bottom-N -funding long, dollar-neutral, rebalance.
Offline on data/backtest.db (funding_cache + kline_cache).
Run: python scripts/backtest_carry.py --mode spot --liq 1
     python scripts/backtest_carry.py --mode spot --liq 0
     python scripts/backtest_carry.py --mode basket
"""
import argparse
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "backtest.db"
I4 = 4 * 3600 * 1000
I8 = 8 * 3600 * 1000

ap = argparse.ArgumentParser(description="Funding-carry backtest (spot-hedged / basket)")
ap.add_argument("--mode", choices=["spot", "basket"], default="spot")
ap.add_argument("--liq", type=int, default=1)
ap.add_argument("--lev", type=float, default=2.0)
ap.add_argument("--entry-thr", type=float, default=0.001)
ap.add_argument("--exit-thr", type=float, default=0.0003)
ap.add_argument("--maxhold-h", type=int, default=72)
ap.add_argument("--fee", type=float, default=0.0015)   # round-trip both legs, fraction of X
ap.add_argument("--mm", type=float, default=0.005)     # maintenance margin rate
ap.add_argument("--liq-fee", type=float, default=0.005)  # liq fee, fraction of margin
ap.add_argument("--N", type=int, default=5)
ap.add_argument("--reb-h", type=int, default=24)
ap.add_argument("--thr", type=float, default=0.0005)
ap.add_argument("--days", type=int, default=365)
ap.add_argument("--train", type=int, default=245)
ap.add_argument("--bootstrap", type=int, default=2000)
ap.add_argument("--seed", type=int, default=7)
a = ap.parse_args()

with closing(sqlite3.connect(str(DB))) as c:
    syms = [r[0] for r in c.execute("select distinct symbol from funding_cache")]
    fund, bars = {}, {}
    for s in syms:
        fr = c.execute("select ts,rate from funding_cache where symbol=? order by ts", (s,)).fetchall()
        fund[s] = {int(t): float(r) for t, r in fr}
        kr = c.execute("select ts,h,c from kline_cache where symbol=? order by ts", (s,)).fetchall()
        if kr:
            bars[s] = (np.array([r[0] for r in kr]), np.array([r[1] for r in kr]),
                       np.array([r[2] for r in kr]))

all_ts = sorted({t for d in fund.values() for t in d})
T0, T1 = min(all_ts), max(all_ts)
cutoff = (datetime.now(timezone.utc).timestamp() - (a.days - a.train) * 86400) * 1000


def price_at(s, T):
    ts, h, c = bars[s]
    k = np.searchsorted(ts, T - I4)
    return float(c[k]) if k < len(ts) and ts[k] == T - I4 else None


def max_high(s, t0, t1):
    ts, h, c = bars[s]
    lo = np.searchsorted(ts, t0)
    hi = np.searchsorted(ts, t1 - I4 + 1)
    return float(h[lo:hi].max()) if hi > lo else 0.0


def fund_sum(s, t0, t1):
    d = fund[s]
    return sum(r for t, r in d.items() if t0 < t <= t1)


def m(r):
    r = np.asarray(r, float)
    if len(r) == 0:
        return 0, float("nan")
    return len(r), r.mean()


def boot_ci(tr, col):
    days = [g[col].to_numpy() for _, g in tr.groupby("day")]
    if len(days) < 5:
        return (float("nan"),) * 3, len(days)
    rng = np.random.default_rng(a.seed)
    nd = len(days)
    out = np.empty(a.bootstrap)
    for b in range(a.bootstrap):
        idx = rng.integers(0, nd, nd)
        out[b] = np.concatenate([days[i] for i in idx]).mean()
    return tuple(np.percentile(out, [5, 50, 95])), nd


def frame(rows):
    tr = pd.DataFrame(rows)
    if tr.empty:
        return tr
    tr["split"] = np.where(tr.ts < cutoff, "train", "val")
    tr["day"] = tr.ts // 86400000
    tr["month"] = pd.to_datetime(tr.ts, unit="ms", utc=True).dt.strftime("%Y-%m")
    return tr


def report(tr, label, unit):
    print(f"\n== {label} ({unit}) ==")
    if tr.empty:
        print("no episodes")
        return
    print(f"{'split':<8}{'n':>6}{'mean':>9}{'sum':>10}")
    for sp in ("train", "val", "all"):
        sub = tr if sp == "all" else tr[tr.split == sp]
        n, mean = m(sub.ret)
        print(f"{sp:<8}{n:>6}{mean:>9.3f}{sub.ret.sum():>10.2f}")
    (lo, med, hi), nd = boot_ci(tr[tr.split == "val"], "ret")
    print(f"val CI90=[{lo:+.3f},{hi:+.3f}] days={nd}")
    if "liq" in tr:
        print(f"liq episodes={int(tr.liq.sum())}/{len(tr)}")
    print("monthly mean:")
    for mo, sub in tr.groupby("month"):
        _, mean = m(sub.ret)
        print(f"  {mo} n={len(sub):>3} mean={mean:+.3f}")


def run_spot():
    cap = 1 + 1 / a.lev
    liq_p = 1 / a.lev - a.mm
    start8 = ((T0 + I8 - 1) // I8) * I8
    grid = list(range(start8, T1, I8))
    print(f"grid={len(grid)} max_rate={max(r for d in fund.values() for r in d.values()):.4f}")
    rows = []
    ep = None
    for T in grid:
        if ep is not None:
            s = ep["sym"]
            liq_hit = False
            if a.liq and max_high(s, ep["last"], T) >= ep["entry_price"] * (1 + liq_p):
                liq_hit = True
            r = fund[s].get(T)
            if not liq_hit and r is not None:
                ep["fund"] += r
            end = liq_hit or r is None or r < a.exit_thr or r <= 0 or (T - ep["t0"]) >= a.maxhold_h * 3600 * 1000
            if end:
                fees = a.fee
                extra = (a.mm + a.liq_fee / a.lev) if liq_hit else 0.0
                net = ep["fund"] - fees - extra
                rows.append(dict(ts=ep["t0"], ret=net / cap * 100, liq=liq_hit,
                                 hold_h=(T - ep["t0"]) / 3600000))
                ep = None
            else:
                ep["last"] = T
        if ep is None:
            best, br = None, a.entry_thr
            for s, d in fund.items():
                if s not in bars:
                    continue
                r = d.get(T)
                if r is not None and r >= br and price_at(s, T) is not None:
                    best, br = s, r
            if best:
                ep = dict(sym=best, t0=T, last=T, entry_price=price_at(best, T), fund=0.0)
    report(frame(rows), f"SPOT-hedged lev={a.lev} liq={a.liq}", "% of capital per episode")


def run_basket():
    reb = a.reb_h * 3600 * 1000
    startreb = ((T0 + reb - 1) // reb) * reb
    grid = list(range(startreb, T1 - reb, reb))
    print(f"grid={len(grid)} max_rate={max(r for d in fund.values() for r in d.values()):.4f}")
    rows = []
    prev = set()
    for T in grid:
        rates = {s: d[T] for s, d in fund.items() if T in d and s in bars}
        shorts = sorted([s for s, r in rates.items() if r >= a.thr], key=lambda s: -rates[s])[:a.N]
        longs = sorted([s for s, r in rates.items() if r <= -a.thr], key=lambda s: rates[s])[:a.N]
        if not shorts or not longs:
            continue
        legs = [(s, -1) for s in shorts] + [(s, 1) for s in longs]
        cur = {s for s, _ in legs}
        turnover = len(cur ^ prev) / max(len(cur), 1)
        prev = cur
        net = 0.0
        ok = True
        for s, d in legs:
            e, x = price_at(s, T), price_at(s, T + reb)
            if e is None or x is None:
                ok = False
                break
            net += d * (x / e - 1)                      # price P&L per $1 notional
            net += (-d) * fund_sum(s, T, T + reb)       # short receives +r, long receives -r
        if not ok:
            continue
        net -= turnover * a.fee
        rows.append(dict(ts=T, ret=net / (2 * a.N) * 100))
    report(frame(rows), f"BASKET N={a.N} reb={a.reb_h}h", "% of gross notional per rebalance")


if __name__ == "__main__":
    if a.mode == "spot":
        run_spot()
    else:
        run_basket()