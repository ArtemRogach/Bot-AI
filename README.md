# 📊 Bot-AI — RSI Scanner + AI Agent for Bybit

Сканер USDT-перпетуалов Bybit по RSI(14) на закрытых 4h-свечах и AI-агент (Qwen через
DashScope) для экспресс-анализа монет по команде в Discord. Уведомления — одним
аккуратным embed, сгруппированным по перекупленности/перепроданности.

## ✨ Возможности

**Сканер**
- Параллельный опрос 500+ пар (REST, thread-local клиенты), цикл выровнен на границу 4h-свечи UTC (+30 с)
- Расчёт только по **закрытым** свечам (без перерисовки индикаторов)
- Фильтры в конфиге: оборот ≥ $1M/24ч, объём свечи, |Δ24ч|, пороги RSI
- Клиентский throttle против rate-limit Bybit; retry/backoff доставки в Discord
- Уведомление — один embed: поля 📈 Перекупленность / 📉 Перепроданность, авто-разбиение при переполнении
- Funding (2 знака) и цена (адаптивная точность) в каждой строке сигнала

**AI-агент (`!analyze TICKER` / `!a` / @mention)**
- Live-данные: Bybit (RSI, MACD, EMA20/50, ATR, дивергенции, funding, OI) + CoinGecko (MC, FDV, supply, dev-активность, соцсети)
- **Мультитаймфрейм 1h/4h/1d** + сводка alignment
- **Динамика funding/OI за 72ч**: средний funding, sign-flips, ΔOI%
- Классификация типа/сети токена; опционально анлоки/вестинг (DropStab)
- Вердикт LONG / SHORT / IGNORE + confidence + аргументы за/против + главный риск
- Cooldown на пользователя и опциональный allowlist

**Аналитика**
- Журнал сигналов и вердиктов в SQLite (`data/signals.db`)
- Оценка hit-rate по журналу (`scripts/evaluate_signals.py`), разбивка по confidence

## 📁 Структура

```
Bot-AI/
├── bot/                      # Python-пакет
│   ├── scanner.py            # RSI-сканер (REST-поллинг Bybit)
│   ├── advanced_metrics.py   # индикаторы, MTF, дивергенции, funding/OI
│   ├── agent_client.py       # агрегация данных + запрос к Qwen
│   ├── cg_scanner.py         # CoinGecko с кэшем
│   ├── token_classifier.py   # категория/сеть токена
│   ├── discord_agent_bot.py  # Discord-бот (!analyze)
│   ├── signal_journal.py     # SQLite-журнал сигналов
│   ├── vesting_client.py     # опциональный провайдер анлоков
│   ├── parser.py             # Playwright-парсер DropStab (опционально)
│   └── data_sync/            # SQLite-кэш маппинга тикер→CoinGecko ID
├── config/                   # config.toml, token_overrides.toml
├── data/                     # cache.db, signals.db (создаются автоматически, не в git)
├── log/                      # логи и debug-артефакты (не в git)
├── scripts/                  # утилиты + cron-синхронизация
├── tests/                    # юнит-тесты
├── run_scanner.py            # точка входа сканера
├── run_bot.py                # точка входа бота
└── requirements.txt, requirements-parser.txt, .env.example, LICENSE
```

## ⚙️ Установка

```bash
git clone https://github.com/ArtemRogach/Bot-AI.git
cd Bot-AI
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # Windows: copy .env.example .env
# отредактируйте .env

# первичная синхронизация маппинга тикеров (создаст data/cache.db)
python -m bot.data_sync.sync_mapping
```

## 🚀 Запуск

```bash
python run_scanner.py            # сканер (или: python -m bot.scanner)
python run_bot.py                # AI-бот (или: python -m bot.discord_agent_bot)
```

## 🔧 Конфигурация

`config/config.toml`: `[rsi]` пороги, `[filters]` оборот/объём/Δ24ч, `[scanner]`
интервал/лимиты/workers/request_gap, `[divergence]` параметры детектора,
`[ai]` модель/temperature, `[classifier]`, `[sync]`.
`config/token_overrides.toml` — ручные переопределения категории/сети.

Переменные окружения (`.env`):

| Переменная | Назначение |
|---|---|
| `BYBIT_API_KEY` / `BYBIT_API_SECRET` | опционально (публичных эндпоинтов достаточно); только read-only |
| `DISCORD_WEBHOOK_URL` | уведомления сканера |
| `DISCORD_BOT_TOKEN` | AI-бот |
| `DASHSCOPE_API_KEY` | ключ Qwen (DashScope intl) |
| `ALLOWED_USER_IDS` | опционально, ID через запятую; пусто = все |
| `ANALYZE_COOLDOWN_SECONDS` | cooldown на пользователя (по умолч. 30) |
| `ENABLE_VESTING` | `true` + playwright → анлоки из DropStab |

## 🧰 Утилиты

```bash
python scripts/check_metrics.py BTC        # live MTF + funding/OI (без ключей)
python scripts/analyze_cli.py BTC [note]   # AI-вердикт в терминал (без Discord)
python scripts/show_journal.py 15          # последние записи журнала
python scripts/evaluate_signals.py --horizons 4,24   # hit-rate
scripts/cron_daily_sync.sh                 # ежедневная синхронизация (Linux)
```

## 🧪 Тесты

```bash
python tests/test_divergence.py
python tests/test_mtf.py
```
## 🐳 Docker

```bash
docker compose build
docker compose run --rm bot python -m bot.data_sync.sync_mapping   # первичный маппинг
docker compose up -d
docker compose logs -f
```
Данные и логи живут в volumes `bot-data` / `bot-log` и переживают пересборку.

## 🗄️ Данные и логи

`data/` и `log/` создаются автоматически и исключены из git. Бэкапы SQLite в WAL-режиме
делайте вместе с файлами `-wal`/`-shm`.

## 📚 Документация

- `USAGE.txt` — пошаговая инструкция по использованию (сервисы, утилиты, бэктест, хранение).
- `DEPLOY.md` — разворачивание на VPS (Docker, cron, безопасность, бэкапы).
- `docs/CONTEXT.md` — архивный контекст проекта: состояние, решения, метрики, уроки, roadmap.
  Передаётся в новую сессию/ветку как промпт для мгновенного восстановления контекста.

## 📄 Лицензия

MIT — см. `LICENSE`.

## ⚠️ Отказ от ответственности

Проект предоставляется «как есть». Не является финансовой рекомендацией.
Используйте на свой страх и риск.