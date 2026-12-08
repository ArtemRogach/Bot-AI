# data_sync/sync_mapping.py
import httpx
import asyncio
import logging
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from data_sync.cache_manager import init_cache, clear_mapping, save_mapping

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

COINGECKO_API = "https://api.coingecko.com/api/v3"


async def fetch_mapping(min_market_cap: int = 1_000_000) -> dict:
    mapping = {}
    page = 1
    
    logger.info(f"📥 Загрузка маппинга (min_cap=${min_market_cap:,})...")
    
    while True:
        await asyncio.sleep(3)
        
        async with httpx.AsyncClient(timeout=30) as client:
            try:
                resp = await client.get(
                    f"{COINGECKO_API}/coins/markets",
                    params={
                        "vs_currency": "usd",
                        "order": "market_cap_desc",
                        "per_page": 250,
                        "page": page,
                        "sparkline": "false"
                    }
                )
                
                if resp.status_code == 429:
                    logger.warning("⚠️ Rate limit, ждём 60с...")
                    await asyncio.sleep(60)
                    continue
                    
                coins = resp.json()
                if not coins:
                    break
                
                stopped = False
                for coin in coins:
                    mc = coin.get("market_cap")
                    if mc is None or mc < min_market_cap:
                        stopped = True
                        break
                    
                    symbol = coin["symbol"].upper()
                    coin_id = coin["id"]
                    
                    if symbol not in mapping:
                        mapping[symbol] = coin_id
                
                if stopped:
                    logger.info(f"🛑 Достигли порога market_cap на странице {page}")
                    break
                    
                page += 1
                logger.info(f"📊 Страница {page}: найдено {len(mapping)} монет")
                
            except Exception as e:
                logger.error(f"❌ Ошибка: {e}")
                break
    
    return mapping


async def main():
    init_cache()
    clear_mapping()
    
    mapping = await fetch_mapping(min_market_cap=1_000_000)
    save_mapping(mapping)
    
    logger.info(f"✅ Синхронизация завершена: {len(mapping)} пар")


if __name__ == "__main__":
    asyncio.run(main())
