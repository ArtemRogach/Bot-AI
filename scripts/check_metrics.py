"""Live-проверка MTF и динамики funding/OI (публичные эндпоинты Bybit, без ключей).
Запуск: python scripts/check_metrics.py BTC
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot.advanced_metrics import fetch_advanced_metrics


async def main():
    symbol = sys.argv[1] if len(sys.argv) > 1 else "BTC"
    data = await fetch_advanced_metrics(symbol)
    print("=== 4h (base) ===")
    for k in ("rsi", "atr_pct", "macd_signal", "ema_trend", "divergence_rsi",
              "funding_rate", "open_interest_usd"):
        print(f"  {k}: {data.get(k)}")
    print("=== MTF ===")
    print("  alignment:", data.get("mtf_alignment"))
    for tf, d in (data.get("mtf") or {}).items():
        print(f"  {tf}: rsi={d.get('rsi')} trend={d.get('ema_trend')} "
              f"macd={d.get('macd_signal')} div={d.get('divergence_rsi')}")
    print("=== dynamics (72h) ===")
    for k in ("funding_avg_24h", "funding_avg_72h", "funding_flips_72h",
              "oi_delta_24h_pct", "oi_delta_72h_pct"):
        print(f"  {k}: {data.get(k)}")


if __name__ == "__main__":
    asyncio.run(main())