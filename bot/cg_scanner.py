# cg_scanner.py
import httpx
import logging
import asyncio
import time
import os
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)
COINGECKO_API = "https://api.coingecko.com/api/v3"
CG_API_KEY = os.getenv("COINGECKO_API_KEY", "").strip()

# In-memory кэш
_live_cache = {}
_CACHE_TTL = 300

def _get_cache_key(coin_id: str) -> str:
    return f"cg_{coin_id}"

# Функция для принудительной очистки кэша (для отладки)
def clear_cache():
    global _live_cache
    _live_cache.clear()
    logger.info("🧹 CoinGecko cache cleared")

async def fetch_live_data(coin_id: str) -> Optional[Dict[str, Any]]:
    cache_key = _get_cache_key(coin_id)
    entry = _live_cache.get(cache_key)
    if entry and time.time() - entry["ts"] < _CACHE_TTL:
        logger.info(f"📦 CoinGecko CACHE HIT: {coin_id}")
        return entry["data"]

    url = f"{COINGECKO_API}/coins/{coin_id}"
    params = {
        "localization": "false", "tickers": "false", "market_data": "true",
        "community_data": "true", "developer_data": "true", "sparkline": "false",
    }
    headers = {"x-cg-demo-api-key": CG_API_KEY} if CG_API_KEY else {}

    for attempt in range(1, 4):
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                resp = await client.get(url, params=params, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                _live_cache[cache_key] = {"data": data, "ts": time.time()}
                return data
            if resp.status_code == 404:
                logger.error(f"❌ CoinGecko 404: {coin_id}")
                return None
            logger.warning(f"⚠️ CoinGecko {resp.status_code} для {coin_id} (попытка {attempt})")
        except (httpx.TimeoutException, httpx.HTTPError) as e:
            logger.warning(f"⚠️ CoinGecko fetch error для {coin_id} (попытка {attempt}): {e}")
        # не блокируем запрос сном: отдаём просроченный кэш, если он есть
        if entry:
            logger.warning(f"🕐 serve stale cache для {coin_id}")
            return entry["data"]
        await asyncio.sleep(2 * attempt)
    return None
