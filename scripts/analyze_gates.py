"""Анализ гейтов G1/G2 по снапшотам бэктеста (офлайн, без сети).

Источник: data/backtest.db (signal_features + signal_outcomes + kline_cache).
Запуск: python scripts/analyze_gates.py [--run-id ID] [--horizon 24]
        [--days 365 --train 245] [--cost 0.1] [--bootstrap 2000]
Граница train/val восстанавливается из run_id (точность ~1 бар).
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
G1 = [0.5, 0.75, 1.0, 1.5, 2.0, 3.0]
G2 = [15, 20, 25, 30, 35]
SHARE_MIN, N_VAL_MIN, DAYS_VAL_MIN = 0.30, 300, 20

ap = argparse.ArgumentParser(description="G1/G2 gate analysis on backtest snapshots (offline)")
ap.add_argument("--run-id", default=None)
ap.add_argument("--horizon", type=int, default=24)
ap.add_argument("--days", type=int, default=365)
ap.add_argument("--train", type=int, default=245)
ap.add_argument("--cost", type=float, default=0.1)
ap.add_argument("--bootstrap", type=int, default=2000)
ap.add_argument("--seed", type=int, default=7)
a = ap.parse_args()

if not DB.exists():
    sys.exit("data/backtest.db not found - run scripts/run_backtest.py first")

with closing(sqlite3.connect(str(DB))) as c:
    run_id = a.run_id or c.execute(
        "select run_id from backtest_results order by run_id desc limit 1").fetchone()[0]
    df = pd.read_sql_query(
        """select f.symbol, f.ts, f.side, f.rsi, f.atr_pct, f.delta, f.slope_atr, f.adx,
                  o.exit, o.max_h, o.min_l, k.c as entry
           from signal_features f
           join signal_outcomes o
             on o.run_id=f.run_id and o.symbol=f.symbol and o.ts=f.ts and o.horizon=?
           join kline_cache k on k.symbol=f.symbol and k.ts=f.ts
           where f.run_id=?""", c, params=(a.horizon, run_id))

if df.empty:
    sys.exit(f"no snapshots for run {run_id} horizon {a.horizon} - check --run-id/--horizon")

run_epoch = datetime.strptime(run_id, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp()
cutoff_ms = (run_epoch - (a.days - a.train) * 86400) * 1000
df["split"] = np.where(df.ts < cutoff_ms, "train", "val")
df["day"] = df.ts // 86400000
df["month"] = pd.to_datetime(df.ts, unit="ms", utc=True).dt.strftime("%Y-%m")

entry = df.entry.to_numpy()
d = df.side.to_numpy()
atr = df.atr_pct.to_numpy()
adverse = np.where(d == 1, (1 - df.min_l.to_numpy() / entry) * 100, (df.max_h.to_numpy() / entry - 1) * 100)
favorable = np.where(d == 1, (df.max_h.to_numpy() / entry - 1) * 100, (1 - df.min_l.to_numpy() / entry) * 100)


def variant_ret(stop=None, tp=None):
    r = d * (df.exit.to_numpy() / entry - 1) * 100
    stop_hit = adverse >= stop * atr if stop is not None else np.zeros(len(df), bool)
    tp_hit = favorable >= tp * atr if tp is not None else np.zeros(len(df), bool)
    if stop is not None:
        r[stop_hit] = -(stop * atr)[stop_hit]
    if tp is not None:
        hit = tp_hit & ~stop_hit  # консервативно: стоп первым
        r[hit] = (tp * atr)[hit]
    return r


df["ret_v0"] = variant_ret()
df["ret_v2b"] = variant_ret(stop=2.0)

# event = первый бар эпизода в зоне; cd24 = не чаще раза в 24ч на символ
df = df.sort_values(["symbol", "ts"]).reset_index(drop=True)
g = df.groupby("symbol")
prev_ts, prev_side = g.ts.shift(1), g.side.shift(1)
df["event"] = prev_ts.isna() | (df.ts - prev_ts > INTERVAL_MS) | (df.side != prev_side)
take = np.zeros(len(df), bool)
last = {}
for i, (sym, ts) in enumerate(zip(df.symbol, df.ts)):
    if sym not in last or ts - last[sym] >= 24 * 3600 * 1000:
        take[i] = True
        last[sym] = ts
df["cd24"] = take

SIDES = {"ALL": df.side.notna(), "SHORT(ob)": df.side == -1, "LONG(os)": df.side == 1}


def m(r):
    r = np.asarray(r, float)
    if len(r) == 0:
        return 0, float("nan"), float("nan")
    return len(r), (r > 0).mean() * 100, r.mean() - a.cost


def row(label, sub, col="ret_v0"):
    n, hit, exp = m(sub[col])
    return f"{label:<28}{n:>7}{hit:>8.1f}{exp:>9.2f}"


def boot_ci(sub, col):
    days = [gg[col].to_numpy() for _, gg in sub.groupby("day")]
    if len(days) < 5:
        return (float("nan"),) * 3, len(days)
    rng = np.random.default_rng(a.seed)
    nd = len(days)
    out = np.empty(a.bootstrap)
    for b in range(a.bootstrap):
        idx = rng.integers(0, nd, nd)
        out[b] = np.concatenate([days[i] for i in idx]).mean() - a.cost
    return tuple(np.percentile(out, [5, 50, 95])), nd


print(f"run={run_id} h={a.horizon} cost={a.cost} symbols={df.symbol.nunique()} signals={len(df)}")
print(f"cutoff(train/val)={datetime.fromtimestamp(cutoff_ms/1000, timezone.utc):%Y-%m-%d} "
      f"days_train={df[df.split=='train'].day.nunique()} days_val={df[df.split=='val'].day.nunique()} "
      f"adx_nan={df.adx.isna().mean()*100:.1f}pct")

print("\n== A. Baseline 24h: side x split (V0 / V2b) ==")
print(f"{'':<28}{'n':>7}{'hit%':>8}{'exp%':>9}")
for col in ("ret_v0", "ret_v2b"):
    for sname, smask in SIDES.items():
        for split in ("train", "val", "all"):
            sub = df[smask] if split == "all" else df[smask & (df.split == split)]
            print(row(f"{col} {sname} {split}", sub, col))

print("\n== B. Monthly exp (V0, net) ==")
piv = df.pivot_table(index="month", columns="side", values="ret_v0", aggfunc="mean")
piv_all = df.groupby("month").ret_v0.mean()
print(f"{'month':<10}{'ALL':>8}{'SHORT':>8}{'LONG':>8}{'n':>7}")
for mo in piv.index:
    n = int((df.month == mo).sum())
    s = piv.loc[mo].get(-1, float("nan")) - a.cost
    l = piv.loc[mo].get(1, float("nan")) - a.cost
    print(f"{mo:<10}{piv_all[mo]-a.cost:>8.2f}{s:>8.2f}{l:>8.2f}{n:>7}")


def grid(colname, thresholds, col="ret_v0"):
    print(f"\n== C. Gate {colname} < t ({col}) ==")
    print(f"{'t':>6}{'n':>7}{'share':>7}{'tr_exp':>8}{'val_exp':>8}{'all_exp':>8}"
          f"{'rej_tr':>8}{'rej_val':>8}{'sh_val':>8}{'ln_val':>8}")
    base_tr = df[df.split == "train"]
    for t in thresholds:
        mask = df[colname] < t
        sub = df[mask]
        rej = df[~mask & df[colname].notna()]
        ntr = int((mask & (df.split == "train")).sum())
        share = ntr / max(len(base_tr), 1)
        _, _, e_tr = m(sub[sub.split == "train"][col])
        _, _, e_va = m(sub[sub.split == "val"][col])
        _, _, e_al = m(sub[col])
        _, _, r_tr = m(rej[rej.split == "train"][col])
        _, _, r_va = m(rej[rej.split == "val"][col])
        _, _, sh = m(sub[(sub.split == "val") & (sub.side == -1)][col])
        _, _, ln = m(sub[(sub.split == "val") & (sub.side == 1)][col])
        print(f"{t:>6}{len(sub):>7}{share:>7.2f}{e_tr:>8.2f}{e_va:>8.2f}{e_al:>8.2f}"
              f"{r_tr:>8.2f}{r_va:>8.2f}{sh:>8.2f}{ln:>8.2f}")


grid("slope_atr", G1)
grid("adx", G2)

print("\n== D. Buckets (V0): exp by feature bin ==")
for colname, bins in (("slope_atr", [0, 0.5, 1, 1.5, 2, 3, 5, 99]),
                      ("adx", [0, 15, 20, 25, 30, 35, 50, 100])):
    b = pd.cut(df[colname], bins)
    print(f"--- {colname} ---")
    print(f"{'bin':<14}{'n':>7}{'tr_exp':>8}{'val_exp':>8}{'sh_all':>8}{'ln_all':>8}")
    for iv, sub in df.groupby(b, observed=True):
        _, _, e_tr = m(sub[sub.split == "train"].ret_v0)
        _, _, e_va = m(sub[sub.split == "val"].ret_v0)
        _, _, sh = m(sub[sub.side == -1].ret_v0)
        _, _, ln = m(sub[sub.side == 1].ret_v0)
        print(f"{str(iv):<14}{len(sub):>7}{e_tr:>8.2f}{e_va:>8.2f}{sh:>8.2f}{ln:>8.2f}")

print("\n== E. Overlap: state vs event vs cooldown24 (V0) ==")
print(f"{'':<28}{'n':>7}{'hit%':>8}{'exp%':>9}")
for mode, mcol in (("state", None), ("event", "event"), ("cd24", "cd24")):
    for sname, smask in SIDES.items():
        mask = smask if mcol is None else (smask & df[mcol])
        for split in ("train", "val"):
            print(row(f"{mode} {sname} {split}", df[mask & (df.split == split)]))


def select(colname, thresholds, col):
    base_tr = df[df.split == "train"]
    best = None
    for t in thresholds:
        mask = df[colname] < t
        sub = df[mask]
        ntr = int((mask & (df.split == "train")).sum())
        share = ntr / max(len(base_tr), 1)
        if share < SHARE_MIN or ntr < 500:
            continue
        _, _, e_tr = m(sub[sub.split == "train"][col])
        if best is None or e_tr > best[1]:
            best = (t, e_tr)
    return best


print("\n== F. Train-selected gates: verdict vs acceptance criteria ==")
for col in ("ret_v0", "ret_v2b"):
    for colname, thresholds in (("slope_atr", G1), ("adx", G2)):
        best = select(colname, thresholds, col)
        if best is None:
            print(f"{col} {colname}: no threshold with share>={SHARE_MIN} and n_train>=500")
            continue
        t = best[0]
        mask = df[colname] < t
        sub = df[mask]
        va = sub[sub.split == "val"]
        ntr, _, e_tr = m(sub[sub.split == "train"][col])
        nva, hit_va, e_va = m(va[col])
        share = ntr / max(len(df[df.split == "train"]), 1)
        (lo, med, hi), nd = boot_ci(va, col)
        i = thresholds.index(t)
        neigh = [thresholds[j] for j in (i - 1, i + 1) if 0 <= j < len(thresholds)]
        stable = 0
        for tn in neigh:
            s2 = df[df[colname] < tn]
            _, _, en = m(s2[s2.split == "train"][col])
            stable += int(en > 0)
        ok = (e_tr > 0) and (e_va > 0) and (lo > 0) and (share >= SHARE_MIN) \
            and (nva >= N_VAL_MIN) and (nd >= DAYS_VAL_MIN)
        print(f"{col} {colname}<{t}: train exp={e_tr:+.2f} (n={ntr}) | val exp={e_va:+.2f} "
              f"(n={nva}, days={nd}) share={share:.2f}")
        print(f"    val bootCI90=[{lo:+.2f},{hi:+.2f}] med={med:+.2f} | neighbors_train_pos={stable}/{len(neigh)}"
              f" | VERDICT={'PASS' if ok else 'FAIL'}")
        for sname, smask in (("SHORT", sub.side == -1), ("LONG", sub.side == 1)):
            s_tr = sub[smask & (sub.split == "train")]
            s_va = sub[smask & (sub.split == "val")]
            _, _, et = m(s_tr[col])
            _, _, ev = m(s_va[col])
            print(f"    {sname}: train={et:+.2f} (n={len(s_tr)}) val={ev:+.2f} (n={len(s_va)})")

print("\n== G. Baseline bootstrap CI (V0 24h, val) ==")
for sname, smask in SIDES.items():
    va = df[smask & (df.split == "val")]
    (lo, med, hi), nd = boot_ci(va, "ret_v0")
    print(f"{sname:<10} days={nd:>3} CI90=[{lo:+.2f},{hi:+.2f}] med={med:+.2f}")