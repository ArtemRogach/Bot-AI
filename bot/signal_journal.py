"""Журнал сигналов и AI-вердиктов (SQLite). Фундамент для калибровки (2.8+)."""
import json
import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

_DB = Path(__file__).resolve().parent.parent / "data" / "signals.db"
_DB.parent.mkdir(parents=True, exist_ok=True)

_COLUMNS = ("ts", "source", "symbol", "timeframe", "price", "rsi", "atr_pct", "delta_24h",
            "recommendation", "confidence", "funding", "oi_usd",
            "divergence_rsi", "divergence_volume", "ema_trend", "macd", "raw_json")


def _conn():
    conn = sqlite3.connect(str(_DB), timeout=10.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA journal_size_limit=8388608;")
    return conn


def init_journal():
    with closing(_conn()) as conn, conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL, source TEXT NOT NULL, symbol TEXT NOT NULL,
                timeframe TEXT, price REAL, rsi REAL, atr_pct REAL, delta_24h REAL,
                recommendation TEXT, confidence INTEGER, funding REAL, oi_usd REAL,
                divergence_rsi TEXT, divergence_volume TEXT, ema_trend TEXT, macd TEXT,
                raw_json TEXT
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_signals_symbol_ts ON signals(symbol, ts)")


def log_signal(source: str, symbol: str, **fields) -> None:
    """Пишет строку журнала. Никогда не роняет вызывающий код."""
    try:
        init_journal()
        row = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": source, "symbol": symbol.upper(),
            "timeframe": fields.get("timeframe"), "price": fields.get("price"),
            "rsi": fields.get("rsi"), "atr_pct": fields.get("atr_pct"),
            "delta_24h": fields.get("delta_24h"),
            "recommendation": fields.get("recommendation"), "confidence": fields.get("confidence"),
            "funding": fields.get("funding"), "oi_usd": fields.get("oi_usd"),
            "divergence_rsi": fields.get("divergence_rsi"),
            "divergence_volume": fields.get("divergence_volume"),
            "ema_trend": fields.get("ema_trend"), "macd": fields.get("macd"),
            "raw_json": json.dumps(fields.get("raw"), ensure_ascii=False, default=str)
                        if fields.get("raw") is not None else None,
        }
        with closing(_conn()) as conn, conn:
            conn.execute(
                f"INSERT INTO signals ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' for _ in _COLUMNS)})",
                [row[c] for c in _COLUMNS],
            )
    except Exception as e:
        logger.warning(f"journal: не удалось записать сигнал {symbol}: {e}")


init_journal()