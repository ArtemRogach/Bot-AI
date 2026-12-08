# cg_scanner.py
import httpx
import logging
import asyncio
import time
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)
COINGECKO_API = "https://api.coingecko.com/api/v3"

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
    
    # Проверка кэша
    if cache_key in _live_cache:
        entry = _live_cache[cache_key]
        if time.time() - entry['ts'] < _CACHE_TTL:
            logger.info(f"📦 CoinGecko CACHE HIT: {coin_id}")
            # Логируем цену из кэша для проверки
            cached_price = entry['data'].get('market_data', {}).get('current_price', {}).get('usd', 'N/A')
            logger.info(f"   Cached price: ${cached_price}")
            return entry['data']
        else:
            logger.info(f"🕐 CoinGecko cache expired for {coin_id}")

    logger.info(f"📡 CoinGecko CACHE MISS: {coin_id} — fetching from API...")
    
    url = f"{COINGECKO_API}/coins/{coin_id}"
    params = {
        "localization": "false",
        "tickers": "false",
        "market_data": "true",
        "community_data": "true",
        "developer_data": "true",
        "sparkline": "false"
    }
    
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.get(url, params=params)
            
            if resp.status_code == 404:
                logger.error(f"❌ CoinGecko 404: coin_id '{coin_id}' не найден")
                return None
            elif resp.status_code == 429:
                logger.warning(f"⚠️ CoinGecko 429 rate limit для {coin_id}")
                await asyncio.sleep(60)
                return None
            elif resp.status_code != 200:
                logger.error(f"❌ CoinGecko {resp.status_code}: {resp.text[:200]}")
                return None
                
            data = resp.json()
            
            # 🔍 КРИТИЧЕСКОЕ ЛОГИРОВАНИЕ: проверяем цену сразу после получения
            api_price = data.get('market_data', {}).get('current_price', {}).get('usd', 'N/A')
            api_volume = data.get('market_data', {}).get('total_volume', {}).get('usd', 'N/A')
            api_mc = data.get('market_data', {}).get('market_cap', {}).get('usd', 'N/A')
            
            logger.info(f"✅ CoinGecko API ответ для {coin_id}:")
            logger.info(f"   💵 Price: ${api_price}")
            logger.info(f"   📊 Volume: ${api_volume}")
            logger.info(f"   🏦 Market Cap: ${api_mc}")
            
            # Сохраняем в кэш
            _live_cache[cache_key] = {'data': data, 'ts': time.time()}
            logger.info(f"💾 Данные сохранены в кэш для {coin_id}")
            
            return data

    except httpx.TimeoutException:
        logger.error(f"⏱️ CoinGecko timeout для {coin_id}")
        return None
    except Exception as e:
        logger.error(f"❌ CoinGecko fetch error: {type(e).__name__}: {e}")
        return None
