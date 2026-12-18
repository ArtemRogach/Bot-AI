"""Confirmed-breakdown short, кондиционированный на рыночный режим (BTC + широта).

Проверка корня режимности: стабилизируется ли знак train/val внутри risk-off/нейтрального режима.
Офлайн по data/backtest.db. Запуск: python scripts/analyze_confirm_regime.py
"""
import argparse
import importlib.util
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("bcs", ROOT / "scripts" / "backtest_confirm_short.py")
bcs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bcs)
I = bcs.I

ap = argparse.ArgumentParser(description="Regime-conditioned confirmed-breakdown short")
ap.add_argument("--days", type=int, default=365)
ap.add_argument("--train", type=int, default=245)
ap.add_argument("--cost", type=float, default=0.1)
ap.add_argument("--tp", type=float, default=10.0)
ap.add_argument("--stop", type=float, default=5.0)
ap.add_argument("--maxhold", type=int, default=180)
ap.add_argument("--fthr", type=float, default=0.00085)
ap.add_argument("--K", type=int, default=36)
ap.add_argument("--bootstrap", type=int, default=2000)
ap.add_argument("--seed", type=int, default=7)
a = ap.parse_args()

with closing(sqlite3.connect(str(bcs.DB))) as c:
    syms = [r[0] for r in c.execute("select distinct symbol from kline_cache")]
    data, fund, closes = {}, {}, {}
    for s in syms:
        rows = c.execute("select ts,o,h,l,c,v from kline_cache where symbol=? order by ts", (s,)).fetchall()
        df = pd.DataFrame(rows, columns=["ts", "o", "h", "l", "c", "v"])
        closes[s] = df.set_index("ts")["c"]
        if bcs.median_daily_turnover(df) >= 1e6:
            data[s] = df
        fr = c.execute("select ts,rate from funding_cache where symbol=? order by ts", (s,)).fetchall()
        if fr:
            fund[s] = (np.array([r[0] for r in fr]), np.array([r[1] for r in fr]))

wide = pd.DataFrame(closes).sort_index()
sma9 = wide.rolling(9).mean()
breadth = (wide > sma9).mean(axis=1)          # доля перпов выше SMA9, по ts
btc = data.get("BTCUSDT")
btc_up4 = btc.set_index("ts")["c"] > btc.set_index("ts")["c"].rolling(50).mean()
bd = btc.assign(day=btc["ts"] // 86400000).groupby("day")["c"].last()
btc_up1 = bd > bd.rolling(20).mean()

cutoff_ms = (datetime.now(timezone.utc).timestamp() - (a.days - a.train) * 86400) * 1000
rows = []
for sym, df in data.items():
    for t in bcs.detect_setups(df, cross_mode="state", K=a.K):
        ts = int(df["ts"].iloc[t])
        arr = fund.get(sym)
        et = ts + I
        r0 = bcs.funding_at_entry(arr, et)
        if r0 is not None and r0 > a.fthr:
            continue
        b = bcs.simulate_bracket(df, t, tp_pct=a.tp, stop_pct=a.stop, maxhold=a.maxhold)
        xt = int(df["ts"].iloc[b["exit_idx"]]) + I
        f = bcs.funding_short(arr, et, xt)
        v = df["v"].iloc[max(t - 20, 0):t]
        vr = float(df["v"].iloc[t] / v.median()) if len(v) and v.median() > 0 else 1.0
        rows.append(dict(ts=ts, net=b["ret"] + f - a.cost, vr=vr,
                         breadth=float(breadth.get(ts, np.nan)),
                         btc4=bool(btc_up4.get(ts, False)),
                         btc1=bool(btc_up1.get(ts // 86400000, False))))
tr = pd.DataFrame(rows)
tr["split"] = np.where(tr.ts < cutoff_ms, "train", "val")
tr["day"] = tr.ts // 86400000


def show(label, sub):
    if sub.empty:
        print(f"{label:<26} no trades")
        return
    ntr, _, et = bcs.m(sub[sub.split == "train"].net)
    nva, _, ev = bcs.m(sub[sub.split == "val"].net)
    _, hit, ea = bcs.m(sub.net)
    (lo, med, hi), nd = bcs.boot_ci(sub[sub.split == "val"], "net", a.bootstrap, a.seed)
    print(f"{label:<26} n_tr={ntr:>4} tr={et:+.2f} n_va={nva:>4} va={ev:+.2f} all={ea:+.2f} "
          f"hit={hit:.1f} vaCI_lo={lo:+.2f}")


print(f"trades={len(tr)}")
print("regime composition (mean breadth / btc1-up share):")
for sp in ("train", "val"):
    sub = tr[tr.split == sp]
    print(f"  {sp}: breadth={sub.breadth.mean():.2f} btc1_up={sub.btc1.mean():.2f}")

print("\n== By breadth tercile ==")
show("breadth<0.35", tr[tr.breadth < 0.35])
show("0.35<=breadth<0.65", tr[(tr.breadth >= 0.35) & (tr.breadth < 0.65)])
show("breadth>=0.65", tr[tr.breadth >= 0.65])

print("\n== By BTC 1d trend ==")
show("BTC1d down", tr[~tr.btc1])
show("BTC1d up", tr[tr.btc1])

print("\n== Combined risk-off (BTC1d down & breadth<0.5) ==")
show("risk-off", tr[(~tr.btc1) & (tr.breadth < 0.5)])
show("risk-off + vr>=1.5", tr[(~tr.btc1) & (tr.breadth < 0.5) & (tr.vr >= 1.5)])
show("risk-on (BTC1d up)", tr[tr.btc1])