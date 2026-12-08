# 📊 RSI Scanner + AI Agent for Bybit

Сканер USDT-перпетуалов Bybit по RSI(14) на 4h + AI-агент (Qwen / DashScope)
для экспресс-анализа монет по команде в Discord.

## ✨ Возможности
- Параллельный REST-опрос 500+ пар (10 потоков), цикл — 4 часа
- Фильтры: оборот ≥ $1M/24ч, объём свечи ≥ $50k, |Δ24ч| ≥ 5%
- RSI(14) > 70 / < 30 → сводный сигнал в Discord (webhook)
- `!analyze TICKER` → live-данные Bybit (RSI, MACD, EMA, ATR, funding, OI, дивергенции)
  + CoinGecko (MC, FDV, supply, dev-активность, соцсети) → вердикт AI: LONG / SHORT / IGNORE
- Кэш CoinGecko (in-memory, 5 мин) и SQLite-маппинг тикер → CoinGecko ID

## 📁 Структура
```
Bot-AI/
├── WebSocketWatcher.py        # RSI-сканер (REST-поллинг Bybit)
├── advanced_metrics.py        # Live-метрики: RSI, MACD, EMA, ATR, дивергенции, funding, OI
├── agent_client.py            # Агрегация данных + запрос к DashScope (Qwen)
├── cg_scanner.py              # CoinGecko-клиент с кэшем
├── token_classifier.py        # Классификация: категория / сеть токена
├── discord_agent_bot.py       # Discord-бот: !analyze / @mention
├── parser.py                  # (опционально) DropStab-парсер, требует playwright
├── config.toml                # Настройки сканера
├── config/token_overrides.toml
├── data_sync/                 # SQLite-кэш + синхронизация маппинга
├── scripts/cron_daily_sync.sh # Ежедневная синхронизация (Linux)
├── requirements.txt
├── requirements-parser.txt    # Опциональные зависимости парсера
└── .env.example
```

## ⚙️ Установка
```bash
git clone https://github.com/ArtemRogach/Bot-AI.git
cd Bot-AI
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env            # Windows: copy .env.example .env
# отредактируйте .env: ключи Bybit, Discord, DashScope

# первичная синхронизация маппинга (создаст data/cache.db.bak, ~2-5 минут)
python -m data_sync.sync_mapping

python WebSocketWatcher.py      # сканер
python discord_agent_bot.py     # AI-бот (отдельный терминал)
```

## 🤖 Использование AI-агента
```
!analyze BTC
!analyze ETH проверь дивергенции
@BotName SOL
```

## 🔓 DropStab-парсер (опционально, экспериментальный)
```bash
pip install -r requirements-parser.txt
playwright install chromium
python parser.py FOLKS --visible
```

## 🔄 Ежедневная синхронизация (Linux-сервер)
```
# crontab -e — каждый день в 03:00
0 3 * * * /opt/Bot-AI/scripts/cron_daily_sync.sh
```
Пути переопределяются переменными `PROJECT_DIR` / `VENV_DIR`.

## ⚠️ Отказ от ответственности
Проект предоставляется «как есть». Не является финансовой рекомендацией.
Используйте на свой страх и риск.

## 📄 Лицензия
MIT — см. [LICENSE](LICENSE)