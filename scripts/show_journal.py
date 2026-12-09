"""Просмотр журнала: python scripts/show_journal.py [N]"""
import sqlite3
import sys
from pathlib import Path

db = Path(__file__).resolve().parent.parent / "data" / "signals.db"
n = int(sys.argv[1]) if len(sys.argv) > 1 else 15
with sqlite3.connect(str(db)) as c:
    for r in c.execute(
        "select ts, source, symbol, recommendation, confidence, rsi "
        "from signals order by id desc limit ?", (n,)
    ):
        print(r)