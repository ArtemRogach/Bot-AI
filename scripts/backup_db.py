"""Онлайн-бэкап SQLite в data/backups (keep 7). Запуск: python scripts/backup_db.py"""
import sqlite3
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
OUT = DATA / "backups"
OUT.mkdir(parents=True, exist_ok=True)
KEEP = 7

for name in ("cache.db", "signals.db", "backtest.db"):
    src = DATA / name
    if not src.exists():
        continue
    dst = OUT / f"{name}.{time.strftime('%Y%m%d')}.bak"
    with closing(sqlite3.connect(str(src))) as s, closing(sqlite3.connect(str(dst))) as d:
        s.backup(d)
    print("backup", dst.name)
    for old in sorted(OUT.glob(f"{name}.*.bak"))[:-KEEP]:
        old.unlink(missing_ok=True)