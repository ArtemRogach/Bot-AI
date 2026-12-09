# agent_client.py
"""
AI Agent Client v3.0 Final
Live data aggregation from CoinGecko + Bybit.
"""
import os
import json
import httpx
import logging
import asyncio
from typing import Optional, Dict, Any

from .cg_scanner import fetch_live_data
from .advanced_metrics import fetch_advanced_metrics
from .token_classifier import classify_token
from .vesting_client import fetch_vesting
from .data_sync.cache_manager import get_coingecko_id
from .signal_journal import log_signal

logger = logging.getLogger(__name__)

DASHSCOPE_API_KEY = os.getenv("DASHSCOPE_API_KEY", "").strip()
CHAT_ENDPOINT = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"

if not DASHSCOPE_API_KEY:
    logger.warning("⚠️ DASHSCOPE_API_KEY not set")


def _safe_float(val, default=0):
    try:
        return float(val) if val is not None else default
    except (ValueError, TypeError):
        return default


def _safe_int(val, default=0):
    try:
        return int(val) if val is not None else default
    except (ValueError, TypeError):
        return default


def _fmt_opt(v, spec=".4f"):
    return f"{v:{spec}}" if v is not None else "N/A"


def _fmt_mtf(mtf: dict) -> str:
    out = []
    for tf in ("1h", "4h", "1d"):
        d = mtf.get(tf) or {}
        if d:
            out.append(f"• {tf}: RSI {d.get('rsi', 'N/A')} | trend {d.get('ema_trend', 'N/A')} "
                       f"| MACD {d.get('macd_signal', 'N/A')} | div {d.get('divergence_rsi', 'NONE')}")
        else:
            out.append(f"• {tf}: N/A")
    return "\n".join(out)


async def search_coingecko_fallback(symbol: str) -> Optional[str]:
    """Только точное совпадение тикера; среди совпадений — топ по market cap."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                "https://api.coingecko.com/api/v3/search",
                params={"query": symbol}
            )
            coins = resp.json().get("coins", [])
            exact = [c for c in coins if (c.get("symbol") or "").upper() == symbol.upper()]
            if not exact:
                return None
            exact.sort(key=lambda c: c.get("market_cap_rank") or 10**9)
            return exact[0]["id"]
    except Exception as e:
        logger.warning(f"⚠️ CoinGecko search failed: {e}")
        return None


async def query_via_dashscope(system_prompt: str, user_content: str) -> dict:
    if not DASHSCOPE_API_KEY:
        return {"error": "DASHSCOPE_API_KEY not configured"}

    payload = {
        "model": "qwen-plus",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content}
        ],
        "temperature": 0.15,
        "top_p": 0.8,
        "response_format": {"type": "json_object"},
        "stream": False
    }

    headers = {
        "Authorization": f"Bearer {DASHSCOPE_API_KEY}",
        "Content-Type": "application/json"
    }

    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(CHAT_ENDPOINT, json=payload, headers=headers)
            
            if resp.status_code == 401:
                logger.error("❌ DashScope 401: Invalid API key")
                return {"error": "Invalid API key"}
            elif resp.status_code == 429:
                logger.warning("⚠️ DashScope 429: Rate limit")
                return {"error": "Rate limit, try later"}
            
            resp.raise_for_status()
            result = resp.json()
            
            if "choices" not in result or not result["choices"]:
                return {"error": "Invalid response format"}
            
            content = result["choices"][0]["message"]["content"]
            return json.loads(content)
            
    except json.JSONDecodeError as e:
        logger.error(f"❌ JSON parse error: {e}")
        return {"error": "Failed to parse AI response"}
    except Exception as e:
        logger.error(f"❌ DashScope error: {e}")
        return {"error": str(e)}


def _base_symbol(symbol: str) -> str:
    """BTCUSDT -> BTC для маппинга CoinGecko. Сам тикер (USDT/USDC) не трогаем."""
    for suffix in ("USDT", "USDC", "PERP", "USD"):
        if symbol.endswith(suffix) and len(symbol) > len(suffix):
            return symbol[: -len(suffix)]
    return symbol


async def query_agent(symbol: str, user_note: Optional[str] = None) -> dict:
    clean_symbol = symbol.upper().strip()
    base_symbol = _base_symbol(clean_symbol)
    logger.info(f"🚀 Starting live analysis for {clean_symbol} (base: {base_symbol})")

    # 1.4: сначала полный тикер, затем базовый
    coin_id = get_coingecko_id(clean_symbol)
    if not coin_id and base_symbol != clean_symbol:
        coin_id = get_coingecko_id(base_symbol)

    if not coin_id:
        logger.warning(f"⚠️ {base_symbol} not in cache, searching...")
        coin_id = await search_coingecko_fallback(base_symbol)

    if not coin_id:
        return {"error": f"Token {clean_symbol} not found in CoinGecko"}

    logger.info(f"✅ CoinGecko ID: {coin_id}")
    logger.info("📡 Fetching live data...")

    results = await asyncio.gather(
        fetch_live_data(coin_id),
        fetch_advanced_metrics(base_symbol),
        fetch_vesting(base_symbol),
        return_exceptions=True,
    )

    cg_data = results[0] if not isinstance(results[0], Exception) else {}
    bybit_data = results[1] if not isinstance(results[1], Exception) else {}
    vesting = results[2] if not isinstance(results[2], Exception) else None

    if not cg_data:
        logger.error("❌ Failed to fetch CoinGecko data")
        return {"error": "Failed to fetch token data"}

    # 1.5: классификация ПОСЛЕ CoinGecko — с реальными категориями и сетями
    clf_data = await classify_token(
        symbol=base_symbol,
        name=cg_data.get("name") or "",
        gecko_id=coin_id,
        cg_categories=cg_data.get("categories") or [],
        platforms=cg_data.get("platforms") or {},
    )
    
    if not cg_data:
        logger.error("❌ Failed to fetch CoinGecko data")
        return {"error": "Failed to fetch token data"}
    
    market_data = cg_data.get("market_data", {})
    dev_data = cg_data.get("developer_data", {})
    comm_data = cg_data.get("community_data", {})
    
    current_price = _safe_float(market_data.get("current_price", {}).get("usd"), 0)
    
    logger.info("📝 Building prompt...")
    
    circ_supply = _safe_float(market_data.get("circulating_supply"), 0)
    max_supply = market_data.get("max_supply")
    max_supply_str = f"{max_supply:,.0f}" if max_supply and max_supply > 0 else "∞"
    
    volume_24h = _safe_float(market_data.get("total_volume", {}).get("usd"), 0)
    market_cap = _safe_float(market_data.get("market_cap", {}).get("usd"), 0)
    fdv = _safe_float(market_data.get("fully_diluted_valuation", {}).get("usd"), 0)
    delta_24h = _safe_float(market_data.get("price_change_percentage_24h"), 0)
    
    twitter_followers = comm_data.get("twitter_followers")
    reddit_subscribers = comm_data.get("reddit_subscribers")
    twitter_str = f"{int(twitter_followers):,}" if twitter_followers and twitter_followers > 0 else "N/A"
    reddit_str = f"{int(reddit_subscribers):,}" if reddit_subscribers and reddit_subscribers > 0 else "N/A"
    
    categories = cg_data.get("categories", []) or []
    categories_str = ', '.join(categories[:3]) if categories else 'N/A'
    
    prompt_data = {
        "symbol": clean_symbol,
        "coin_id": coin_id,
        "price": current_price,
        "volume_24h": volume_24h,
        "market_cap": market_cap,
        "fdv": fdv,
        "delta_24h": delta_24h,
        "circ_supply": circ_supply,
        "max_supply_str": max_supply_str,
        "commits_4w": _safe_int(dev_data.get("commit_count_4_weeks"), 0),
        "stars": _safe_int(dev_data.get("stars"), 0),
        "twitter_str": twitter_str,
        "reddit_str": reddit_str,
        "categories_str": categories_str,
        "rsi": bybit_data.get("rsi"),
        "atr_pct": bybit_data.get("atr_pct"),
        "macd": bybit_data.get("macd_signal"),
        "ema": bybit_data.get("ema_trend"),
        "funding": bybit_data.get("funding_rate"),
        "divergence_rsi": bybit_data.get("divergence_rsi", "NONE"),
        "divergence_volume": bybit_data.get("divergence_volume", "NONE"),
        "price_trend": bybit_data.get("price_trend"),
        "oi_usd": bybit_data.get("open_interest_usd"),
        "ema20": bybit_data.get("ema20"),
        "ema50": bybit_data.get("ema50"),
        "category": clf_data.get("category", "Unknown"),
        "chain": clf_data.get("chain", "Unknown"),
        "next_unlock": (vesting or {}).get("next_unlock") or "N/A",
        "vesting_amount": (vesting or {}).get("vesting_amount") or "N/A",
    }
    
    system_prompt = """
You are a professional cryptocurrency analyst.
Provide concise, data-driven analysis.

Respond STRICTLY in JSON format with this structure:
{
  "situation": {
    "price": 0.5784,
    "volume_24h": 743000,
    "token_type": "MEME",
    "blockchain": "Unknown"
  },
  "technicals": {
    "oi_usd": 0,
    "rsi": 45.2,
    "macd": "NEUTRAL",
    "ema": "NEUTRAL",
    "atr_pct": 4.42,
    "price_trend": "BEARISH",
    "funding": 0.005,
    "divergence_rsi": "NONE",
    "divergence_volume": "NONE",
    "mtf_alignment": "MIXED_BULL"
  },
  "fundamentals": {
    "dev_commits": 0,
    "github_stars": 0,
    "fdv_usd": 0,
    "market_cap_usd": 0,
    "next_unlock": "N/A"
  },
  "decision": {
    "recommendation": "IGNORE",
    "confidence": 38,
    "reasons_for": ["Reason 1", "Reason 2"],
    "reasons_against": ["Risk 1", "Risk 2"]
  },
  "justification": "2-3 sentences explaining the decision",
  "key_risk": "Main risk in one sentence"
}

RULES:
- recommendation: ONLY "LONG", "SHORT", or "IGNORE"
- confidence: 0-100
- Use Russian language for text fields
- If data unavailable, use 0 or "N/A"
- Be objective and risk-aware
- If next_unlock is "N/A" and FDV is much larger than market_cap, flag unlock/dilution risk
- Weigh multi-timeframe alignment: counter-trend 1h signals against the 1d trend deserve lower confidence
- Use funding/OI dynamics (avg funding, sign flips, OI delta) to gauge squeeze/positioning risk
"""

    alignment = bybit_data.get("mtf_alignment") or "UNKNOWN"
    mtf_block = _fmt_mtf(bybit_data.get("mtf") or {})
    fa24 = _fmt_opt(bybit_data.get("funding_avg_24h"))
    fa72 = _fmt_opt(bybit_data.get("funding_avg_72h"))
    flips = bybit_data.get("funding_flips_72h")
    oi24 = _fmt_opt(bybit_data.get("oi_delta_24h_pct"), ".2f")
    oi72 = _fmt_opt(bybit_data.get("oi_delta_72h_pct"), ".2f")

    user_content = f"""
Analyze token: {prompt_data['symbol']} ({prompt_data['coin_id']})

📊 CURRENT SITUATION:
• Price: ${prompt_data['price']}
• Volume 24h: ${prompt_data['volume_24h']:,.0f}
• 24h Change: {prompt_data['delta_24h']:+.2f}%
• Type: {prompt_data['category']} | Chain: {prompt_data['chain']}

📈 TECHNICALS (Live from Bybit):
• OI: ${prompt_data['oi_usd'] or 0:,.0f}
• RSI(14): {prompt_data['rsi'] or 'N/A'}
• MACD: {prompt_data['macd'] or 'N/A'}
• EMA: {prompt_data['ema'] or 'N/A'} (20: {prompt_data['ema20'] or 'N/A'} | 50: {prompt_data['ema50'] or 'N/A'})
• ATR: {prompt_data['atr_pct'] or 'N/A'}%
• Trend: {prompt_data['price_trend'] or 'N/A'}
• Funding: {prompt_data['funding'] or 0:.4f}%
• Div (RSI): {prompt_data['divergence_rsi']}
• Div (Vol): {prompt_data['divergence_volume']}

🧭 MULTI-TIMEFRAME (alignment: {alignment}):
{mtf_block}

💓 FUNDING / OI DYNAMICS (72h):
• Funding avg 24h: {fa24}% | 72h: {fa72}%
• Funding sign flips (72h): {flips if flips is not None else 'N/A'}
• OI Δ24h: {oi24}% | Δ72h: {oi72}%

🏛️ FUNDAMENTALS:
• Market Cap: ${prompt_data['market_cap']:,.0f}
• FDV: ${prompt_data['fdv']:,.0f}
• Circulating: {prompt_data['circ_supply']:,.0f} / {prompt_data['max_supply_str']}
• Dev Commits (4w): {prompt_data['commits_4w']}
• GitHub Stars: {prompt_data['stars']}
• Twitter: {prompt_data['twitter_str']}
• Reddit: {prompt_data['reddit_str']}
• Categories: {prompt_data['categories_str']}
• Next unlock: {prompt_data['next_unlock']}
• Vesting amount: {prompt_data['vesting_amount']}

{user_note or 'Provide comprehensive analysis and recommendation.'}
"""
    
    logger.info("🤖 Querying AI model...")
    result = await query_via_dashscope(system_prompt, user_content)
    
    if "error" in result:
        return result
    
    # === FIX: Merge factual technical data with AI analysis ===
    if "technicals" not in result:
        result["technicals"] = {}
    
    factual_tech = {
        "rsi": bybit_data.get("rsi"),
        "macd": bybit_data.get("macd_signal"),
        "ema": bybit_data.get("ema_trend"),
        "ema20": bybit_data.get("ema20"),
        "ema50": bybit_data.get("ema50"),
        "atr_pct": bybit_data.get("atr_pct"),
        "price_trend": bybit_data.get("price_trend"),
        "funding": bybit_data.get("funding_rate"),
        "oi_usd": bybit_data.get("open_interest_usd"),
        "divergence_rsi": bybit_data.get("divergence_rsi", "NONE"),
        "divergence_volume": bybit_data.get("divergence_volume", "NONE"),
        "mtf_alignment": bybit_data.get("mtf_alignment"),
        "mtf": bybit_data.get("mtf"),
        "funding_avg_24h": bybit_data.get("funding_avg_24h"),
        "funding_avg_72h": bybit_data.get("funding_avg_72h"),
        "funding_flips_72h": bybit_data.get("funding_flips_72h"),
        "oi_delta_24h_pct": bybit_data.get("oi_delta_24h_pct"),
        "oi_delta_72h_pct": bybit_data.get("oi_delta_72h_pct"),
    }
    
    for key, value in factual_tech.items():
        if key not in result["technicals"] or result["technicals"][key] is None:
            result["technicals"][key] = value
    
    if "situation" not in result:
        result["situation"] = {}
    result["situation"]["price"] = current_price
    result["situation"]["volume_24h"] = volume_24h
    result["situation"]["token_type"] = clf_data.get("category", "Unknown")
    result["situation"]["blockchain"] = clf_data.get("chain", "Unknown")

    if "fundamentals" not in result:
        result["fundamentals"] = {}
    result["fundamentals"]["next_unlock"] = (vesting or {}).get("next_unlock") or "N/A"
    result["current_price"] = current_price
    log_signal(
        source="agent", symbol=base_symbol, timeframe="240",
        price=current_price, rsi=bybit_data.get("rsi"), atr_pct=bybit_data.get("atr_pct"),
        delta_24h=delta_24h,
        recommendation=result.get("decision", {}).get("recommendation"),
        confidence=result.get("decision", {}).get("confidence"),
        funding=bybit_data.get("funding_rate"), oi_usd=bybit_data.get("open_interest_usd"),
        divergence_rsi=bybit_data.get("divergence_rsi"),
        divergence_volume=bybit_data.get("divergence_volume"),
        ema_trend=bybit_data.get("ema_trend"), macd=bybit_data.get("macd_signal"),
        raw=result,
    )
    logger.info("✅ Analysis complete")
    return result
