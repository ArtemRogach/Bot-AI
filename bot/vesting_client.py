"""
Опциональный провайдер анлоков/вестинге (DropStab через parser.py).
Включение: ENABLE_VESTING=true в .env + установленный playwright.
Кэш 24ч — анлоки меняются редко. Без провайдера поле = N/A.
"""
import asyncio
import logging
import os
import time

logger = logging.getLogger(__name__)

ENABLED = os.getenv("ENABLE_VESTING", "false").lower() in ("1", "true", "yes")
_TIMEOUT = 90      # сек: запуск браузера + рендер страницы
_TTL = 24 * 3600
_cache = {}


async def fetch_vesting(symbol: str):
    """{'next_unlock': ..., 'vesting_amount': ...} или None."""
    if not ENABLED:
        return None

    key = symbol.upper().strip()
    hit = _cache.get(key)
    if hit and time.time() - hit["ts"] < _TTL:
        return hit["data"]

    try:
        from . import parser as dropstab_parser  # lazy: playwright не обязателен
    except ImportError:
        logger.warning("vesting: parser/playwright недоступен")
        return None

    try:
        data = await asyncio.wait_for(dropstab_parser.main(key, headless=True), timeout=_TIMEOUT)
    except Exception as e:
        logger.warning(f"vesting: {key} → {type(e).__name__}: {e}")
        return None

    if not data:
        return None

    result = {
        "next_unlock": (data.get("next_unlock") or {}).get("date"),
        "vesting_amount": (data.get("vesting_info") or {}).get("amount"),
    }
    _cache[key] = {"data": result, "ts": time.time()}
    logger.info(f"vesting: {key} → {result}")
    return result