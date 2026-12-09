# data_sync/cache_manager.py
import sqlite3
import logging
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
    return conn


def init_cache():
    with get_connection() as conn:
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
    with get_connection() as conn:
        now = datetime.utcnow().isoformat()
        conn.executemany(
            "INSERT OR REPLACE INTO cg_mapping (symbol, coin_id, updated_at) VALUES (?, ?, ?)",
            [(sym.upper(), cid, now) for sym, cid in mapping.items()]
        )
    logger.info(f"💾 Сохранено {len(mapping)} пар в маппинг")


def get_coingecko_id(symbol: str) -> Optional[str]:
    clean = symbol.upper().strip()
    with get_connection() as conn:
        cursor = conn.execute(
            "SELECT coin_id FROM cg_mapping WHERE symbol = ?",
            (clean,)
        )
        row = cursor.fetchone()
        return row["coin_id"] if row else None


def clear_mapping():
    with get_connection() as conn:
        conn.execute("DELETE FROM cg_mapping")
    logger.info("🧹 Маппинг очищен")

# Автосоздание схемы при импорте (идемпотентно).
# .db больше не хранятся в git — таблица должна появиться до первого запроса.
init_cache()