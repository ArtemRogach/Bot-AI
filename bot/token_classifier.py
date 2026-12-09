# token_classifier.py
import os
import re
import logging
from pathlib import Path
from typing import Optional, Dict, List

try:
    import tomllib
except ModuleNotFoundError:
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None

logger = logging.getLogger(__name__)

PROJECT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_DIR / "config" / "token_overrides.toml"

CATEGORY_KEYWORDS = {
    "meme": ["meme", "dog", "cat", "pepe", "shib", "wojak", "bonk", "floki"],
    "rwa": ["rwa", "real world", "tokenized", "property", "real estate", "commodity"],
    "tradfi": ["tradfi", "bank", "finance", "payment", "stablecoin", "fiat"],
    "defi": ["defi", "dex", "amm", "lending", "yield", "staking", "liquidity"],
    "gaming": ["game", "gaming", "nft", "metaverse", "play-to-earn", "virtual"],
    "ai": ["ai", "artificial intelligence", "machine learning", "neural"],
    "infrastructure": ["infra", "oracle", "bridge", "layer", "scaling", "interoperability"],
    "privacy": ["privacy", "anonymous", "zk", "monero", "zcash"],
}

CHAIN_KEYWORDS = {
    "ethereum": ["ethereum", "eth", "erc-20"],
    "bsc": ["binance", "bsc", "bep-20"],
    "solana": ["solana", "sol", "spl"],
    "arbitrum": ["arbitrum", "arb"],
    "optimism": ["optimism", "op"],
    "polygon": ["polygon", "matic", "pos"],
    "avalanche": ["avalanche", "avax"],
    "base": ["base"],
    "ton": ["ton", "the open network"],
    "sui": ["sui"],
    "aptos": ["aptos"],
    "bitcoin": ["bitcoin", "btc", "ordinal", "brc-20"],
    "tron": ["tron", "trx", "trc-20"],
}


def _load_manual_overrides() -> Dict[str, Dict]:
    if not CONFIG_PATH.exists() or tomllib is None:
        return {}
    try:
        with open(CONFIG_PATH, "rb") as f:
            return tomllib.load(f)
    except Exception as e:
        logger.warning(f"⚠️ Ошибка чтения token_overrides.toml: {e}")
        return {}


def _classify_by_keywords(name: str, symbol: str) -> Optional[str]:
    text = f"{name} {symbol}".lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(kw in text for kw in keywords):
            return category
    return None


def _classify_by_coingecko_categories(cg_categories: List[str]) -> Optional[str]:
    if not cg_categories:
        return None
    
    priority_map = {
        "meme-token": "meme",
        "real-world-assets": "rwa",
        "decentralized-finance-defi": "defi",
        "gaming": "gaming",
        "artificial-intelligence": "ai",
        "privacy-coin": "privacy",
    }
    
    for cat in cg_categories:
        cat_lower = cat.lower()
        if cat_lower in priority_map:
            return priority_map[cat_lower]
        words = set(re.split(r"[^a-z0-9]+", cat_lower))
        for key in CATEGORY_KEYWORDS:
            if key in words:
                return key
    return None


def _detect_chain(name: str, symbol: str, platforms: Dict[str, str]) -> str:
    if platforms:
        for platform in platforms.keys():
            for chain, keywords in CHAIN_KEYWORDS.items():
                if any(kw in platform.lower() for kw in keywords):
                    return chain
    
    text = f"{name} {symbol}".lower()
    for chain, keywords in CHAIN_KEYWORDS.items():
        if any(kw in text for kw in keywords):
            return chain
    
    return "unknown"


async def classify_token(
    symbol: str,
    name: str = "",
    gecko_id: Optional[str] = None,
    cg_categories: Optional[List[str]] = None,
    platforms: Optional[Dict[str, str]] = None
) -> Dict[str, str]:
    clean_symbol = symbol.upper().strip()
    
    overrides = _load_manual_overrides()
    if clean_symbol in overrides:
        cfg = overrides[clean_symbol]
        return {
            "category": cfg.get("category", "unknown"),
            "chain": cfg.get("chain", _detect_chain(name, symbol, platforms or {})),
            "source": "manual"
        }
    
    if cg_categories:
        category = _classify_by_coingecko_categories(cg_categories)
        if category:
            return {
                "category": category,
                "chain": _detect_chain(name, symbol, platforms or {}),
                "source": "coingecko"
            }
    
    category = _classify_by_keywords(name, symbol)
    
    return {
        "category": category or "other",
        "chain": _detect_chain(name, symbol, platforms or {}),
        "source": "heuristic"
    }


def format_classification_badge(category: str, chain: str) -> str:
    category_emojis = {
        "meme": "🐕", "rwa": "🏠", "tradfi": "🏦", "defi": "🔄",
        "gaming": "🎮", "ai": "🤖", "infrastructure": "⚙️", "privacy": "🔐", "other": "📦",
    }
    chain_emojis = {
        "ethereum": "Ξ", "bsc": "🟡", "solana": "◎", "arbitrum": "🔵",
        "optimism": "🔴", "polygon": "🟣", "avalanche": "🔺", "base": "🔷",
        "ton": "🔷", "sui": "💧", "aptos": "🌙", "bitcoin": "₿", "tron": "🔴", "unknown": "🔗",
    }
    
    cat_emoji = category_emojis.get(category, "📦")
    chain_emoji = chain_emojis.get(chain, "🔗")
    
    return f"{cat_emoji}{chain_emoji} {category.upper()} | {chain.capitalize()}"
