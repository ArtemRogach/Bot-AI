"""Гигиена данных и логов. Запуск раз в сутки (cron/timer): python scripts/prune_data.py"""
import os
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "signals.db"
LOG_DIR = ROOT / "log"
LOGS_DIR = ROOT / "logs"

SIGNALS_TTL_DAYS = int(os.getenv("SIGNALS_TTL_DAYS", "90"))
DROPSTAB_TTL_DAYS = int(os.getenv("DROPSTAB_TTL_DAYS", "7"))
SYNC_LOG_TTL_DAYS = int(os.getenv("SYNC_LOG_TTL_DAYS", "14"))


def aggregate(conn, cutoff_iso):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS daily_stats (
            day TEXT, source TEXT, recommendation TEXT, n INTEGER,
            PRIMARY KEY (day, source, recommendation)
        )
    """)
    conn.execute("""
        INSERT INTO daily_stats (day, source, recommendation, n)
        SELECT substr(ts,1,10), source, recommendation, COUNT(*)
        FROM signals WHERE ts < ?
        GROUP BY 1,2,3
        ON CONFLICT(day, source, recommendation) DO UPDATE SET n = n + excluded.n
    """, (cutoff_iso,))


def main():
    now = time.time()
    cutoff_iso = datetime.fromtimestamp(now - SIGNALS_TTL_DAYS * 86400, tz=timezone.utc).isoformat(timespec="seconds")

    removed = 0
    if DB.exists():
        conn = sqlite3.connect(str(DB))
        try:
            aggregate(conn, cutoff_iso)
            removed = conn.execute("DELETE FROM signals WHERE ts < ?", (cutoff_iso,)).rowcount
            conn.commit()          # VACUUM запрещён внутри транзакции
            conn.execute("VACUUM")
        finally:
            conn.close()

    drop = 0
    if LOG_DIR.exists():
        for p in LOG_DIR.glob("dropstab_*"):
            if now - p.stat().st_mtime > DROPSTAB_TTL_DAYS * 86400:
                p.unlink(missing_ok=True); drop += 1

    sync = 0
    if LOGS_DIR.exists():
        for p in LOGS_DIR.glob("sync_*.log"):
            if now - p.stat().st_mtime > SYNC_LOG_TTL_DAYS * 86400:
                p.unlink(missing_ok=True); sync += 1

    # чистка backtest-БД, если давно не обновлялась
    bt = ROOT / "data" / "backtest.db"
    bt_removed = 0
    if bt.exists() and now - bt.stat().st_mtime > int(os.getenv("BACKTEST_TTL_DAYS", "30")) * 86400:
        bt.unlink(missing_ok=True); bt_removed = 1

    du = shutil.disk_usage(ROOT)
    used_pct = du.used / du.total * 100
    print(f"prune: signals={removed} dropstab={drop} sync_logs={sync} backtest={bt_removed} | "
          f"disk {used_pct:.1f}% used ({du.free // 2**20} MB free)")
    if used_pct > 80:
        print("⚠️ WARNING: диск занят >80%")


if __name__ == "__main__":
    main()