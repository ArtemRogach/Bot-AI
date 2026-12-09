# discord_agent_bot.py
import os
import sys
import discord
import logging
import time
from pathlib import Path
from dotenv import load_dotenv

# Загружаем .env из директории скрипта
# Корень проекта (bot/ -> root); .env и логи берём из корня
ROOT = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=ROOT / ".env")

logger = logging.getLogger(__name__)
_LOG_DIR = ROOT / "log"
_LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(_LOG_DIR / "ai_bot.log", encoding="utf-8"), logging.StreamHandler(sys.stdout)]
)

from .agent_client import query_agent
# === 2.6: allowlist + per-user cooldown ===
ALLOWED_USER_IDS = {
    int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(";", ",").split(",")
    if x.strip().isdigit()
}
ANALYZE_COOLDOWN = float(os.getenv("ANALYZE_COOLDOWN_SECONDS", "30"))
_last_analyze = {}

intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)

def fmt_price(price):
    """Умное форматирование цен с защитой от None/0."""
    # ✅ Явная проверка на None и пустые значения
    if price is None:
        return "—"
    if price == "" or price == "None":
        return "—"
    
    try:
        p = float(price)
        
        # ✅ Проверка на 0 после конвертации
        if p == 0:
            return "$0.00"
        
        # ✅ Адаптивный формат для разных ценовых диапазонов
        if p < 0.000001:
            return f"${p:.10f}"    # $0.0000001234
        elif p < 0.0001:
            return f"${p:.8f}"     # $0.00001234
        elif p < 0.01:
            return f"${p:.6f}"     # $0.000452
        elif p < 1:
            return f"${p:.4f}"     # $0.5823
        elif p < 1000:
            return f"${p:,.2f}"    # $742.50
        else:
            return f"${p:,.0f}"    # $75,110
            
    except (ValueError, TypeError) as e:
        logger.debug(f"⚠️ fmt_price error: {e} for value: {price}")
        return "—"


def fmt(val, fmt_str=".2f"):
    """Общее форматирование."""
    if val is None:
        return "—"
    try:
        v = float(val)
        return f"{v:{fmt_str}}"
    except:
        return str(val)


def fmt_big(val):
    if val is None:
        return "—"
    try:
        v = float(val)
        if v >= 1e9:
            return f"${v/1e9:.2f}B"
        elif v >= 1e6:
            return f"${v/1e6:.2f}M"
        elif v >= 1e3:
            return f"${v/1e3:.1f}K"
        return f"${v:.2f}"
    except:
        return "—"


@client.event
async def on_ready():
    logger.info(f"✅ Bot v3.0 ready: {client.user}")


@client.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    is_cmd = message.content.lower().startswith(("!analyze", "!a"))
    is_mention = client.user in message.mentions
    
    if not (is_cmd or is_mention):
        return

    # === 🔧 ИСПРАВЛЕНИЕ: Правильный парсинг тикера ===
    parts = message.content.split()
    ticker = None
    
    # Если это команда (!analyze) — пропускаем первое слово
    # Если это упоминание (@бот) — тоже пропускаем первое слово
    if is_cmd:
        start_idx = 1
    elif is_mention and parts[0].startswith("<@"):
        start_idx = 1
    else:
        start_idx = 0
    
    if len(parts) > start_idx:
        ticker = parts[start_idx].upper().lstrip("$#!")
    
    if not ticker or len(ticker) < 2:
        await message.reply(f"⚠️ Использование: `!analyze <TICKER>`\nПример: `!analyze BTC`")
        return

    uid = message.author.id
    if ALLOWED_USER_IDS and uid not in ALLOWED_USER_IDS:
        await message.reply("⛔ Команда доступна только разрешённым пользователям.")
        return

    now = time.time()
    last = _last_analyze.get(uid, 0.0)
    if now - last < ANALYZE_COOLDOWN:
        wait = int(ANALYZE_COOLDOWN - (now - last)) + 1
        await message.reply(f"⏳ Cooldown: подождите {wait} с перед следующим анализом.")
        return
    _last_analyze[uid] = now

    logger.info(f"🔍 Запрос анализа для: {ticker}")
    loading = await message.reply(f"🔄 Сбор live-данных: {ticker}...")

    try:
        result = await query_agent(ticker)
        
        if "error" in result:
            await loading.edit(content=f"❌ {result['error']}")
            return

        dec = result.get("decision", {})
        rec = dec.get("recommendation", "IGNORE").upper()
        conf = dec.get("confidence", 50)
        
        colors = {"LONG": 0x00ff00, "SHORT": 0xff0000, "IGNORE": 0x888888}
        emojis = {"LONG": "🟢", "SHORT": "🔴", "IGNORE": "⚪"}
        
        embed = discord.Embed(
            title=f"{emojis.get(rec, '⚪')} AI Анализ: {ticker}",
            description=result.get("justification", "Нет обоснования"),
            color=colors.get(rec, 0x888888)
        )
        
        sit = result.get("situation", {})
        price = result.get("current_price", sit.get("price"))
        
        embed.add_field(name="📊 Текущая ситуация", value=(
            f"💵 **Цена:** {fmt_price(price)}\n"
            f"📉 **Объем 24ч:** {fmt_big(sit.get('volume_24h'))}\n"
            f"🏷️ **Тип:** {sit.get('token_type', '—')} | {sit.get('blockchain', '—')}"
        ), inline=False)
        
        tech = result.get("technicals", {})
        tech_text = (
            f"📦 **OI:** {fmt_big(tech.get('oi_usd'))}\n"
            f"📈 **RSI:** {fmt(tech.get('rsi'))} | **MACD:** {tech.get('macd', '—')}\n"
            f"🌊 **EMA:** {tech.get('ema', '—')} (20: {fmt_price(tech.get('ema20'))} | 50: {fmt_price(tech.get('ema50'))})\n"
            f"🔥 **Trend:** {tech.get('price_trend', '—')} | **Funding:** {fmt(tech.get('funding'), '.3f')}%\n"
            f"📐 **Div (RSI):** {tech.get('divergence_rsi', 'NONE')}\n"
            f"📊 **Div (Vol):** {tech.get('divergence_volume', 'NONE')}"
        )
        embed.add_field(name="📈 Техническая картина", value=tech_text, inline=False)

        mtf = tech.get("mtf") or {}
        mtf_lines = []
        for tf in ("1h", "4h", "1d"):
            d = mtf.get(tf) or {}
            mtf_lines.append(f"{tf}: RSI {fmt(d.get('rsi'))} | {d.get('ema_trend', '—')}")
        dyn = (f"Funding 24h: {fmt(tech.get('funding_avg_24h'), '.3f')}% | "
               f"OI Δ24h: {fmt(tech.get('oi_delta_24h_pct'), '.1f')}%")
        embed.add_field(
            name=f"🧭 MTF: {tech.get('mtf_alignment', '—')}",
            value="\n".join(mtf_lines) + "\n" + dyn,
            inline=False,
        )
        fund = result.get("fundamentals", {})
        fund_text = (
            f"👨‍💻 **Dev:** {fund.get('dev_commits', 0)} commits | {fund.get('github_stars', 0)}⭐\n"
            f"🏦 **FDV:** {fmt_big(fund.get('fdv_usd'))}\n"
            f"💰 **MC:** {fmt_big(fund.get('market_cap_usd'))}\n"
            f"🔓 **Unlock:** {fund.get('next_unlock') or '—'}"
        )
        embed.add_field(name="🏛️ Фундаментал", value=fund_text, inline=False)
        
        reasons_for = dec.get("reasons_for", [])
        reasons_against = dec.get("reasons_against", [])
        
        rec_text = (
            f"✅ **За ({len(reasons_for)}):**\n" + "\n".join(f"• {r}" for r in reasons_for[:2]) + "\n"
            f"❌ **Против ({len(reasons_against)}):**\n" + "\n".join(f"• {r}" for r in reasons_against[:2])
        )
        embed.add_field(name=f"🎯 Решение: {rec} ({conf}%)", value=rec_text, inline=False)
        
        embed.add_field(name="⚠️ Главный риск", value=result.get("key_risk", "—"), inline=False)
        embed.set_footer(text="Live Data • Не фин. совет")
        
        await loading.edit(content=None, embed=embed)

    except Exception as e:
        await loading.edit(content=f"❌ Ошибка: {e}")
        logger.exception("Bot error")


if __name__ == "__main__":
    token = os.getenv("DISCORD_BOT_TOKEN")
    if not token:
        logger.critical("❌ DISCORD_BOT_TOKEN не найден в .env!")
        sys.exit(1)
    logger.info("🚀 Запуск бота...")
    client.run(token)
