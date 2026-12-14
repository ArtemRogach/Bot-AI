"""Тонкий REST API поверх журнала (фундамент под Android-клиент).
Запуск: python -m bot.api  ->  http://127.0.0.1:8000
"""
import json
import os
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "signals.db"
SCHEMA_VERSION = 1
API_TOKEN = os.getenv("API_TOKEN", "").strip()

app = FastAPI(title="Bot-AI API", version="0.1.0")
_bearer = HTTPBearer(auto_error=False)


def auth(cred: HTTPAuthorizationCredentials = Depends(_bearer)):
    if API_TOKEN and (not cred or cred.credentials != API_TOKEN):
        raise HTTPException(401, "invalid token")
    return True


def _conn():
    conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def _has_db():
    return DB.exists()


def _table(c, name):
    return c.execute("select 1 from sqlite_master where type='table' and name=?", (name,)).fetchone() is not None


@app.get("/api/health")
def health(_: bool = Depends(auth)):
    du = shutil.disk_usage(ROOT)
    n, last = 0, None
    if _has_db():
        with closing(_conn()) as c:
            n = c.execute("select count(*) from signals").fetchone()[0]
            last = c.execute("select max(ts) from signals").fetchone()[0]
    return {"schema_version": SCHEMA_VERSION, "status": "ok",
            "disk": {"used_pct": round(du.used / du.total * 100, 1), "free_mb": du.free // 2**20},
            "db": {"signals": n, "last_ts": last}}


@app.get("/api/signals")
def signals(symbol: str = "", source: str = "", recommendation: str = "",
            limit: int = Query(50, le=500), offset: int = 0, _: bool = Depends(auth)):
    if not _has_db():
        return {"schema_version": SCHEMA_VERSION, "total": 0, "items": []}
    q = "select id, ts, source, symbol, recommendation, confidence, price, rsi from signals where 1=1"
    args = []
    if symbol:
        q += " and symbol = ?"; args.append(symbol.upper())
    if source:
        q += " and source = ?"; args.append(source)
    if recommendation:
        q += " and recommendation = ?"; args.append(recommendation)
    q += " order by id desc limit ? offset ?"; args += [limit, offset]
    with closing(_conn()) as c:
        items = [dict(r) for r in c.execute(q, args)]
        total = c.execute("select count(*) from signals").fetchone()[0]
    return {"schema_version": SCHEMA_VERSION, "total": total, "items": items}


@app.get("/api/signals/{sid}")
def signal(sid: int, _: bool = Depends(auth)):
    if not _has_db():
        raise HTTPException(404, "not found")
    with closing(_conn()) as c:
        row = c.execute("select * from signals where id = ?", (sid,)).fetchone()
    if not row:
        raise HTTPException(404, "not found")
    d = dict(row)
    if d.get("raw_json"):
        d["raw"] = json.loads(d["raw_json"])
    d["schema_version"] = SCHEMA_VERSION
    return d


@app.get("/api/stats/summary")
def summary(_: bool = Depends(auth)):
    by, daily = [], []
    if _has_db():
        with closing(_conn()) as c:
            by = [dict(r) for r in c.execute("select source, recommendation, count(*) n from signals group by 1,2")]
            if _table(c, "daily_stats"):
                daily = [dict(r) for r in c.execute("select * from daily_stats order by day desc limit 90")]
    return {"schema_version": SCHEMA_VERSION, "by": by, "daily": daily}


@app.get("/api/stats/calibration")
def calibration(_: bool = Depends(auth)):
    bins = {"0-39": 0, "40-59": 0, "60-79": 0, "80-100": 0}
    table = {}
    if _has_db():
        with closing(_conn()) as c:
            for (conf,) in c.execute("select confidence from signals where source='agent' and confidence is not null"):
                if conf < 40: bins["0-39"] += 1
                elif conf < 60: bins["40-59"] += 1
                elif conf < 80: bins["60-79"] += 1
                else: bins["80-100"] += 1
            if _table(c, "calibration"):
                for r in c.execute("select grp,horizon,n,hits,expectancy from calibration"):
                    table[(r["grp"], r["horizon"])] = dict(r)
    out = []
    for k, v in bins.items():
        row = table.get((f"agent:conf{k}", 4))
        out.append({"bin": k, "n": v,
                    "hit_rate": round(row["hits"] / row["n"] * 100, 1) if row and row["n"] else None,
                    "expectancy": row["expectancy"] if row else None})
    return {"schema_version": SCHEMA_VERSION, "bins": out,
            "detail": [{"grp": g, "horizon": h, **s} for (g, h), s in sorted(table.items())]}


@app.get("/api/stats/backtest")
def backtest(_: bool = Depends(auth)):
    p = ROOT / "data" / "backtest.db"
    rows = []
    if p.exists():
        with closing(sqlite3.connect(f"file:{p}?mode=ro", uri=True)) as c:
            c.row_factory = sqlite3.Row
            rows = [dict(r) for r in c.execute(
                "select * from backtest_results where run_id=(select max(run_id) from backtest_results) "
                "order by variant, horizon, split")]
    return {"schema_version": SCHEMA_VERSION, "rows": rows}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000)