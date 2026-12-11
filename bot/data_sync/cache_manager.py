import sqlite3
import logging
from contextlib import closing
from pathlib import Path
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)

CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "data"
CACHE_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DB = CACHE_DIR / "cache.db"


def get_connection():
    conn = sqlite3.connect(str(CACHE_DB), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA journal_size_limit=8388608;")  # WAL <= 8 МБ
    conn.execute("PRAGMA wal_autocheckpoint=1000;")
    return conn


def init_cache():
    with closing(get_connection()) as conn, conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cg_mapping (
                symbol TEXT PRIMARY KEY,
                coin_id TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_symbol ON cg_mapping(symbol)")
    logger.info(f"✅ Кэш инициализирован: {CACHE_DB}")


def save_mapping(mapping: dict):
    with closing(get_connection()) as conn, conn:
        now = datetime.utcnow().isoformat()
        conn.executemany(
            "INSERT OR REPLACE INTO cg_mapping (symbol, coin_id, updated_at) VALUES (?, ?, ?)",
            [(sym.upper(), cid, now) for sym, cid in mapping.items()]
        )
    logger.info(f"💾 Сохранено {len(mapping)} пар в маппинг")


def get_coingecko_id(symbol: str) -> Optional[str]:
    clean = symbol.upper().strip()
    with closing(get_connection()) as conn:
        cursor = conn.execute("SELECT coin_id FROM cg_mapping WHERE symbol = ?", (clean,))
        row = cursor.fetchone()
        return row["coin_id"] if row else None


def clear_mapping():
    with closing(get_connection()) as conn, conn:
        conn.execute("DELETE FROM cg_mapping")
    logger.info("🧹 Маппинг очищен")


init_cache()