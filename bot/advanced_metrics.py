# advanced_metrics.py
"""
Live-расчет индикаторов на основе свечей Bybit.
Использует pandas.ewm для надёжного расчёта EMA.
"""
import httpx
import pandas as pd
import ta
import time
import logging
import asyncio
from typing import Dict, Any, Optional, Tuple

logger = logging.getLogger(__name__)
BYBIT_API = "https://api.bybit.com/v5"

from pathlib import Path
try:
    import tomllib           # Python 3.11+
except ModuleNotFoundError:
    import tomli as tomllib  # Python 3.10: уже есть в requirements.txt

_CFG_PATH = Path(__file__).resolve().parent.parent / "config" / "config.toml"
try:
    with open(_CFG_PATH, "rb") as _f:
        _DIV_CFG = tomllib.load(_f).get("divergence", {})
except (FileNotFoundError, tomllib.TOMLDecodeError):
    _DIV_CFG = {}

DIV_LOOKBACK = int(_DIV_CFG.get("lookback", 5))
DIV_WINDOW   = int(_DIV_CFG.get("window", 50))
DIV_MIN_GAP  = int(_DIV_CFG.get("min_gap", 5))
DIV_MAX_GAP  = int(_DIV_CFG.get("max_gap", 40))

def _drop_unclosed(df: Optional[pd.DataFrame], interval_minutes: int = 240) -> Optional[pd.DataFrame]:
    """Убирает последнюю свечу, если она ещё не закрыта (иначе индикаторы перерисовываются)."""
    if df is None or df.empty:
        return df
    last_ts = int(df["ts"].iloc[-1])
    close_ts = last_ts + interval_minutes * 60 * 1000
    if time.time() * 1000 < close_ts:
        return df.iloc[:-1].copy()
    return df

async def fetch_advanced_metrics(symbol: str) -> Dict[str, Any]:
    """MTF (1h/4h/1d) + funding/OI снапшот и динамика. Плоские поля = 4h."""
    bybit_symbol = symbol.upper().replace("USDT", "") + "USDT"
    logger.info(f"📊 Calculating MTF metrics for {bybit_symbol}")
    mtf = await fetch_mtf_metrics(bybit_symbol)
    base = mtf.get("4h", {})
    res = await asyncio.gather(
        _fetch_ticker(bybit_symbol),
        fetch_funding_oi_history(bybit_symbol),
        return_exceptions=True,
    )
    ticker = res[0] if isinstance(res[0], dict) else {"funding_rate": 0, "open_interest_usd": 0}
    history = res[1] if isinstance(res[1], dict) else {}
    return {**base, **ticker, **history, "mtf": mtf, "mtf_alignment": _mtf_alignment(mtf)}


async def _fetch_klines(symbol: str, limit: int = 150, interval: str = "240") -> Optional[pd.DataFrame]:
    """Загружает свечи с Bybit."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{BYBIT_API}/market/kline", params={
                "category": "linear", "symbol": symbol, "interval": interval, "limit": limit
            })
            resp_json = resp.json()
            result = resp_json.get("result", {})
            data_list = result.get("list", [])
            
            # ✅ ЯВНАЯ ПРОВЕРКА: вместо обрезанного `if not`
            if len(data_list) == 0:
                logger.warning(f"⚠️ No kline data for {symbol}")
                return None
            
            # Bybit формат: [timestamp, open, high, low, close, volume, turnover]
            df = pd.DataFrame(data_list, columns=["ts", "open", "high", "low", "close", "vol", "turn"])
            
            for col_name in ["open", "high", "low", "close", "vol"]:
                df[col_name] = pd.to_numeric(df[col_name], errors="coerce")
            
            # Bybit отдаёт от новых к старым → сортируем по времени
            df = df.sort_values("ts").reset_index(drop=True)
            
            return df
    except Exception as e:
        logger.warning(f"⚠️ Klines fetch failed: {e}")
        return None


async def _fetch_ticker(symbol: str) -> Dict[str, Any]:
    """Загружает тикер с Funding и OI."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{BYBIT_API}/market/tickers", params={
                "category": "linear", "symbol": symbol
            })
            item = resp.json().get("result", {}).get("list", [{}])[0]
            return {
                "funding_rate": float(item.get("fundingRate", 0)) * 100,
                "open_interest_usd": float(item.get("openInterestValue", 0)),
            }
    except Exception as e:
        logger.warning(f"⚠️ Ticker fetch failed: {e}")
        return {"funding_rate": 0, "open_interest_usd": 0}


MTF_INTERVALS = {"1h": ("60", 60), "4h": ("240", 240), "1d": ("D", 1440)}


async def _metrics_for_tf(symbol: str, interval: str, minutes: int) -> Dict[str, Any]:
    klines = await _fetch_klines(symbol, limit=150, interval=interval)
    klines = _drop_unclosed(klines, minutes)
    return _calc_indicators(klines)


async def fetch_mtf_metrics(symbol: str) -> Dict[str, Any]:
    keys = list(MTF_INTERVALS)
    results = await asyncio.gather(
        *[_metrics_for_tf(symbol, *MTF_INTERVALS[k]) for k in keys],
        return_exceptions=True,
    )
    return {k: (r if isinstance(r, dict) else {}) for k, r in zip(keys, results)}


def _mtf_alignment(mtf: dict) -> str:
    trends = [(mtf.get(tf) or {}).get("ema_trend") for tf in ("1h", "4h", "1d")]
    trends = [t for t in trends if t]
    if not trends:
        return "UNKNOWN"
    if all(t == "BULLISH" for t in trends):
        return "ALIGNED_BULL"
    if all(t == "BEARISH" for t in trends):
        return "ALIGNED_BEAR"
    bull = sum(t == "BULLISH" for t in trends)
    bear = sum(t == "BEARISH" for t in trends)
    if bull > bear:
        return "MIXED_BULL"
    if bear > bull:
        return "MIXED_BEAR"
    return "NEUTRAL"


def _parse_funding(items, now_ms):
    rows = sorted(((int(i["fundingRateTimestamp"]), float(i["fundingRate"]) * 100) for i in items),
                  key=lambda x: x[0])
    if not rows:
        return None, None, None
    r72 = [r for _, r in rows]
    r24 = [r for ts, r in rows if ts >= now_ms - 24 * 3600 * 1000]
    avg72 = sum(r72) / len(r72)
    avg24 = sum(r24) / len(r24) if r24 else None
    flips = sum(1 for a, b in zip(r72, r72[1:]) if a != 0 and b != 0 and (a > 0) != (b > 0))
    return (round(avg24, 4) if avg24 is not None else None), round(avg72, 4), flips


def _parse_oi(items, now_ms):
    rows = sorted(((int(i["timestamp"]), float(i["openInterest"])) for i in items), key=lambda x: x[0])
    if len(rows) < 2:
        return None, None
    now_v = rows[-1][1]

    def at(hours):
        target = now_ms - hours * 3600 * 1000
        cand = [v for ts, v in rows if ts <= target]
        return cand[-1] if cand else rows[0][1]

    o24, o72 = at(24), at(72)
    d24 = (now_v / o24 - 1) * 100 if o24 else None
    d72 = (now_v / o72 - 1) * 100 if o72 else None
    return (round(d24, 2) if d24 is not None else None), (round(d72, 2) if d72 is not None else None)


async def fetch_funding_oi_history(symbol: str, hours: int = 72) -> Dict[str, Any]:
    out = {"funding_avg_24h": None, "funding_avg_72h": None, "funding_flips_72h": None,
           "oi_delta_24h_pct": None, "oi_delta_72h_pct": None}
    now_ms = int(time.time() * 1000)
    start_ms = now_ms - hours * 3600 * 1000
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            fr, oi = await asyncio.gather(
                client.get(f"{BYBIT_API}/market/funding/history", params={
                    "category": "linear", "symbol": symbol,
                    "startTime": start_ms, "endTime": now_ms, "limit": 200}),
                client.get(f"{BYBIT_API}/market/open-interest", params={
                    "category": "linear", "symbol": symbol, "intervalTime": "1h",
                    "startTime": start_ms, "endTime": now_ms, "limit": 200}),
            )
        f_list = fr.json().get("result", {}).get("list", []) or []
        o_list = oi.json().get("result", {}).get("list", []) or []
        a24, a72, flips = _parse_funding(f_list, now_ms)
        d24, d72 = _parse_oi(o_list, now_ms)
        out.update(funding_avg_24h=a24, funding_avg_72h=a72, funding_flips_72h=flips,
                   oi_delta_24h_pct=d24, oi_delta_72h_pct=d72)
    except Exception as e:
        logger.warning(f"⚠️ funding/OI history failed for {symbol}: {e}")
    return out


def _find_extrema(series: pd.Series, lookback: int = 5) -> Tuple[pd.Series, pd.Series]:
    """
    Локальные экстремумы: бар — минимум/максимум окна ±lookback.
    Крайние lookback баров пивотами быть не могут: неполное окно → NaN → False
    (фикс бага .astype(bool), где NaN превращался в True).
    """
    window = lookback * 2 + 1
    pivot_low = series.rolling(window=window, center=True, min_periods=window).apply(
        lambda x: x.argmin() == lookback, raw=True
    ).eq(1)
    pivot_high = series.rolling(window=window, center=True, min_periods=window).apply(
        lambda x: x.argmax() == lookback, raw=True
    ).eq(1)
    return pivot_low, pivot_high


def _last_two_pivots(mask: pd.Series, min_gap: int, max_gap: int) -> Optional[Tuple[int, int]]:
    """Два последних подтверждённых пивота с допустимым расстоянием между ними."""
    idx = mask.index[mask].tolist()
    if len(idx) < 2:
        return None
    p1, p2 = idx[-2], idx[-1]
    if min_gap <= (p2 - p1) <= max_gap:
        return p1, p2
    return None


def _detect_price_rsi_divergence(
    df: pd.DataFrame,
    rsi_series: pd.Series,
    lookback: int = DIV_LOOKBACK,
    window: int = DIV_WINDOW,
    min_gap: int = DIV_MIN_GAP,
    max_gap: int = DIV_MAX_GAP,
) -> str:
    """
    Классическая регулярная дивергенция цена–RSI по двум пивотам ЦЕНЫ:
      BEARISH — цена делает более высокий максимум (HH), RSI на этих барах ниже (LH);
      BULLISH — цена делает более низкий минимум (LL), RSI на этих барах выше (HL).
    RSI берётся в тех же барах, что и пивоты цены.
    """
    if df is None or len(df) < 50:
        return "NONE"

    close = df["close"].iloc[-window:]
    rsi = rsi_series.iloc[-window:]
    price_low, price_high = _find_extrema(close, lookback)

    # Медвежья: два максимума цены
    pair = _last_two_pivots(price_high, min_gap, max_gap)
    if pair:
        p1, p2 = pair
        if close.loc[p2] > close.loc[p1] and rsi.loc[p2] < rsi.loc[p1]:
            return "BEARISH"

    # Бычья: два минимума цены
    pair = _last_two_pivots(price_low, min_gap, max_gap)
    if pair:
        p1, p2 = pair
        if close.loc[p2] < close.loc[p1] and rsi.loc[p2] > rsi.loc[p1]:
            return "BULLISH"

    return "NONE"


def _detect_price_volume_divergence(df: pd.DataFrame) -> str:
    """Детекция дивергенции Цена-Объем."""
    if len(df) < 30:
        return "NONE"
    
    prices = df["close"].iloc[-30:].copy()
    volumes = df["vol"].iloc[-30:].copy()
    
    price_trend = prices.corr(pd.Series(range(len(prices))))
    volume_trend = volumes.corr(pd.Series(range(len(volumes))))
    
    if price_trend is not None and volume_trend is not None:
        if price_trend > 0.3 and volume_trend < -0.3:
            return "BEARISH"
        if price_trend < -0.3 and volume_trend > 0.3:
            return "BULLISH"
    
    return "NONE"


def _calc_indicators(df: pd.DataFrame) -> Dict[str, Any]:
    """Расчет всех индикаторов."""
    if df is None or len(df) < 50:
        return {}
    
    try:
        close = df["close"]
        high = df["high"]
        low = df["low"]
        
        current_price = close.iloc[-1]
        
        # RSI
        rsi = ta.momentum.RSIIndicator(close, window=14).rsi().iloc[-1]
        
        # ATR
        atr = ta.volatility.AverageTrueRange(high, low, close, window=14).average_true_range().iloc[-1]
        atr_pct = (atr / current_price) * 100 if current_price > 0 else 0
        
        # MACD
        macd_obj = ta.trend.MACD(close, window_slow=26, window_fast=12, window_sign=9)
        macd_hist = macd_obj.macd_diff().iloc[-1]
        macd_signal = "BULLISH" if macd_hist > 0 else "BEARISH"
        
        # ✅ EMA через pandas.ewm (надёжнее чем ta.EMAIndicator)
        ema20 = close.ewm(span=20, adjust=False).mean().iloc[-1]
        ema50 = close.ewm(span=50, adjust=False).mean().iloc[-1]
        
        # 🔍 Sanity check: EMA должны быть близки к цене
        if ema20 < current_price * 0.1 or ema20 > current_price * 10:
            logger.warning(f"⚠️ EMA20 anomaly: {ema20} vs price {current_price}")
            ema20 = current_price
        if ema50 < current_price * 0.1 or ema50 > current_price * 10:
            logger.warning(f"⚠️ EMA50 anomaly: {ema50} vs price {current_price}")
            ema50 = current_price
        
        # Trend по EMA
        if ema20 > ema50:
            price_trend = "BULLISH"
        elif ema20 < ema50:
            price_trend = "BEARISH"
        else:
            price_trend = "NEUTRAL"
        
        # Дивергенции
        rsi_series = ta.momentum.RSIIndicator(close, window=14).rsi()
        divergence_rsi = _detect_price_rsi_divergence(df, rsi_series)
        divergence_volume = _detect_price_volume_divergence(df)
        
        if divergence_rsi == divergence_volume and divergence_rsi != "NONE":
            divergence = divergence_rsi
        elif divergence_rsi != "NONE":
            divergence = divergence_rsi
        elif divergence_volume != "NONE":
            divergence = divergence_volume
        else:
            divergence = "NONE"
        
        return {
            "rsi": round(float(rsi), 1),
            "atr_pct": round(float(atr_pct), 2),
            "macd_signal": macd_signal,
            "ema_trend": price_trend,
            "divergence": divergence,
            "divergence_rsi": divergence_rsi,
            "divergence_volume": divergence_volume,
            "price_trend": price_trend,
            "current_price": float(current_price),
            "ema20": round(float(ema20), 8),  # ✅ 8 знаков для низко-ценных
            "ema50": round(float(ema50), 8),
        }
    except Exception as e:
        logger.error(f"❌ Calc error: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return {}
