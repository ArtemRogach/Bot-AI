# КОНТЕКСТ ПРОЕКТА Bot-AI (архив ветки разработки)
Состояние на: 2026-12-16. Ориентир-коммит: ветка main, последние коммиты серии
"Phase 4.5 / preflight / deploy". СВЕРЬ: `git log --oneline -15` и `python scripts/preflight.py`.
Этот документ — ориентация; ground truth = код + preflight + CI. Метрики ниже режимно-зависимы:
ПЕРЕСЧИТАЙ (`run_calibration.py`, `run_backtest.py`), не торгуй по старым числам.

## 0. Кто пользователь и стиль общения
- Русскоязычный трейдер криптовалютных перпетуалов; анализ в мобильном TradingView.
- Любит структурированный разбор: мультитаймфрейм (1Ч/4Ч/1Д), таблицы уровней/сценариев,
  субъективные вероятности, фундаментальный контекст (анлоки/делистинги/эксплойты), предупреждения о рисках.
- Работает итеративно: присылает скриншоты терминала/графиков, ждёт пересчёта и сравнений.
- ЖЕЛЕЗНОЕ ПРАВИЛО: любой проверенный код коммитить+пушить СРАЗУ (потеря работы уже случалась, см. п.10).

## 1. Проект и окружение
- Repo: https://github.com/ArtemRogach/Bot-AI (public, MIT).
- Локально: D:\Projects\Bot-AI, Windows, Python 3.15.2, venv .venv.
- Прод: VPS Ubuntu 26.04 LTS arm64, /opt/Bot-AI, deploy-юзер (sudo+docker), Docker Compose v5.8.1,
  образ python:3.12-slim. Локальные копии scanner/bot ДОЛЖНЫ быть остановлены (иначе дубли embed и расхождение журналов).
- CI: .github/workflows/ci.yml = jobs lint-test (ruff+pytest) + docker build; зелёный = gate перед деплоем.

## 2. Архитектура и файлы
bot/ (пакет): scanner.py (REST-поллинг Bybit, закрытые 4h-свечи, цикл по границе UTC+30с, фильтры,
  client-side throttle, embed-уведомления grouped 📈/📉, funding 2dp + адаптивная цена, журнал);
  advanced_metrics.py (RSI/MACD/EMA/ATR, дивергенции, MTF 1h/4h/1d + alignment, funding/OI история 72ч);
  agent_client.py (агрегация Bybit+CoinGecko+vesting -> Qwen/DashScope, MTF-промпт, вердикт LONG/SHORT/IGNORE+confidence);
  cg_scanner.py (CoinGecko кэш TTL300 + retry/backoff + serve-stale + demo-key);
  token_classifier.py; discord_agent_bot.py (!analyze/!a/@mention, cooldown+allowlist, embed MTF);
  signal_journal.py (SQLite WAL); vesting_client.py + parser.py (DropStab/Playwright, гейт PARSER_DEBUG);
  calibration.py (hit/exp -> таблица calibration); backtest.py (медианный universe, walk-forward, MAE/MFE,
  варианты, train/val, data/backtest.db); api.py (FastAPI read-only REST); logging_setup.py (ротация+JSON);
  data_sync/{cache_manager,sync_mapping}.py (маппинг тикер->CoinGecko, SQLite).
config/: config.toml ([rsi],[filters],[scanner],[divergence],[ai],[classifier],[sync]), token_overrides.toml.
data/: cache.db, signals.db, backtest.db, backups/ (в Docker — named volume bot-data).
log/: rsi_monitor.log, ai_bot.log (ротация 5MB x4), dropstab_* (TTL7, только PARSER_DEBUG).
logs/: sync_YYYYMMDD.log (TTL14). scripts/: check_metrics, analyze_cli, show_journal, evaluate_signals,
  run_calibration, run_backtest, prune_data, backup_db, preflight, cron_daily_sync.sh, migrate_layout.
tests/: test_divergence, test_mtf, test_cg_stale, test_api, test_calibration (11 passed).
Корень: run_scanner.py, run_bot.py (точки входа), Dockerfile, docker-compose.yml, requirements.txt,
  requirements.lock (fastapi 0.167.0, uvicorn 0.56.0, audioop-lts==0.2.2 ; python_version>="3.13"),
  pyproject.toml (pytest pythonpath=["."], ruff select E9/F63/F7/F82), README.md, USAGE.txt, DEPLOY.md, LICENSE.

## 3. Реализовано по фазам
- Ф0 гигиена git: .gitignore/.gitattributes/LICENSE, cron в scripts/, purge артефактов из истории.
- Ф1: фиксы парсера/дивергенций, _base_symbol, vesting-провайдер.
- Ф2: закрытые свечи+выравнивание цикла; MTF 1h/4h/1d; funding/OI динамика; min|Δ24ч|; cooldown/allowlist;
  журнал сигналов; evaluate_signals (hit-rate).
- Hardening: Bybit throttle (ErrCode 10006), Discord webhook retry/backoff.
- Рефактор layout: весь код в bot/, конфиги config/, логи log/, БД data/; точки входа run_*.py.
- Ф3: pinned requirements.lock; Dockerfile+compose (scanner/bot/api, volumes, log-limits 10m x3);
  pytest+ruff; CoinGecko retry/stale/demo-key; JSON-логи; CI.
- Гигиена диска: ротация логов; SQLite WAL caps + closing; parser debug-gate; prune_data (retention+daily_stats);
  датированные sync-логи; docker log-limits.
- API: FastAPI read-only, bearer API_TOKEN, schema_version=1 (контракт под Android).
- Ф4.1 калибровка: hit-rate + expectancy (net of cost) -> таблица calibration; API enrichment.
- Ф4.5 бэктест: медианный universe (спайк-устойчивый), per-bar ликвидность, walk-forward без lookahead,
  MAE/MFE, варианты/стопы/TP/инверсия, train/val split, backtest.db lifecycle.
- Деплой+харднинг VPS: ufw (только SSH), SSH-ключи+без пароля/root, fail2ban, unattended-upgrades, sysctl, swap;
  compose up (3 сервиса), cron 4 задачи, api на 127.0.0.1:8000 + SSH-туннель.

## 4. Ключевые метрики и решения (ПЕРЕСЧИТАТЬ, режимно-зависимы)
- Бэктест 90д: universe=221, signals=6630. Горизонт 24ч рабочий; 4ч ~0/минус.
  val (n=3009): V0 exp+1.00; V3(TP2xATR)+0.93; V2b(stop2xATR)+0.84. train~0 -> край РЕЖИМНЫЙ.
  V1/V1+V2 ОТКЛОНЕНЫ (n~29, знак train/val разный = regime-luck). V2(stop1x)/V4(инверсия) отрицательны.
- Варианты: V0 сырой mean-reversion; V1 +trend-фильтр EMA50(4h); V2 стоп1xATR; V2b стоп2xATR;
  V3 тейк2xATR; V4 инверсия; V1+V2 комбинация.
- Уроки: узкий стоп вредит mean-reversion (whipsaw); TP обрезает крупные плюсы (выигрыша не дал);
  высокий hit% при exp<0 = ловушка; решать по exp и по VALIDATION, n>=30.
- Прод-кандидат (после V5-gate): mean-reversion 24ч + широкий стоп 2xATR (V2b) как риск-кап.
- Ранняя живая калибровка (малая выборка, устарела): OVERBOUGHT 4h hit46.5/exp-0.38; 24h hit65.4/exp-2.45;
  OVERSOLD 4h 38.1/-0.46; 24h 20.6/-4.32. Не использовать как есть.

## 5. Хранение и жизненный цикл (диск-осознанность)
- signals.db: сырые TTL90д (prune), перед удалением свёртка в daily_stats; calibration-агрегаты живут вечно.
- backtest.db: kline_cache окно=max(days) за прогоны + kline_meta (пагинация, инкрементальный добор);
  backtest_results/signal_features/signal_outcomes последние 10 прогонов; --purge удаляет целиком;
  prune сносит если >30д (BACKTEST_TTL_DAYS). Снапшоты фичей сигналов хранятся (10 прогонов).
- cache.db: перезапись синком; WAL<=8MB (journal_size_limit), closing-соединения.
- log/: ротация 5MB x4; dropstab_* TTL7 (только PARSER_DEBUG=true). logs/: sync_* TTL14.
- backups/: backup_db.py онлайн-бэкап keep7, ВНУТРИ volume bot-data (НЕ /opt/Bot-AI/data на хосте!).
  Смотреть: docker compose exec bot ls /app/data/backups; offsite: docker run --rm -v bot-ai_bot-data:/d alpine tar czf - /d/backups.
- prune_data.py печатает % диска, warning >80%.

## 6. API (контракт для Android)
GET /api/health | /api/signals?symbol=&source=&recommendation=&limit=&offset= | /api/signals/{id} |
/api/stats/summary | /api/stats/calibration | /api/stats/backtest.
Auth: если API_TOKEN задан -> Authorization: Bearer <token>. schema_version в каждом ответе (аддитивная эволюция).
Read-only (mode=ro). Наружу не торчит (127.0.0.1); Android позже через reverse-proxy+TLS.

## 7. Конфиг и env (значения в .env, НЕ в документе)
BYBIT_API_KEY/SECRET (опц, read-only), DISCORD_WEBHOOK_URL, DISCORD_BOT_TOKEN, DASHSCOPE_API_KEY,
ALLOWED_USER_IDS, ANALYZE_COOLDOWN_SECONDS, ENABLE_VESTING, COINGECKO_API_KEY, API_TOKEN,
PARSER_DEBUG, SIGNALS_TTL_DAYS, DROPSTAB_TTL_DAYS, SYNC_LOG_TTL_DAYS, BACKTEST_TTL_DAYS.
config/config.toml: request_gap_seconds (throttle), signals_per_block удалён (embed вместо блоков), rsi upper70/lower30.

## 8. Эксплуатация
- compose: scanner(run_scanner.py), bot(run_bot.py), api(python -m bot.api, healthcheck TCP, ports 127.0.0.1:8000).
- cron (deploy-юзер): 03:00 sync_mapping; 03:30 prune_data; 04:00 backup_db; вс 05:00 pull+up.
- Доступ к API: ssh -L 8000:127.0.0.1:8000 user@vps; curl с Bearer.
- Обновление: git pull && docker compose build && docker compose up -d (volumes сохраняются).
- Мониторинг: compose ps/logs; cron_*.log утром; ss -tlnp (только 127.0.0.1:8000).

## 9. Инциденты и уроки (не повторять)
- git filter-repo --force = hard-reset: снёс НЕзакоммиченные MTF/hardening/scripts/tests -> восстановлены вручную.
  ПРАВИЛО: коммит ДО любого переписывания истории.
- Тег-опечатка v.3.0 (с точкой) мешала удалению; удалять по точному имени ref.
- audioop-lts (dep discord.py, py>=3.13) ломал py3.12 Docker -> маркер "; python_version >= \"3.13\"" в lock;
  после pip-compile маркер возвращать.
- pytest console-script не добавляет cwd -> pythonpath=["."] в pyproject.
- VACUUM нельзя в транзакции -> commit перед VACUUM (prune).
- argparse help: одиночный % -> экранировать %%.
- Контейнерный preflight: git отсутствует (skip), .env нет но env-переменные инжектятся (принимать).
- Бэкапы в named volume, не в хост-директории проекта.
- Локальный+VPS scanner одновременно = дубли embed/журналов -> локальный остановить.

## 10. Оговорки методов
Survivorship (делистнутые недоступны); lookahead исключён (решение по прошлым свечам); издержки константой
--cost (0.1% round-trip); funding не моделируется; малый n<30 ненадёжен; край режимный (нужен gate).

## 11. Roadmap (следующая ветка)
1) V5: мягкий regime-gate (|наклон EMA50 4h| / ADX / нейтральный 1d) + mean-reversion 24ч; прогон train+val;
   если exp>0 на обоих -> встроить gate+стоп2xATR в прод-сканер/агента, пересчитать калибровку.
2) Доработка бэктеста (режимы, funding-модель, больше вариантов) — по необходимости.
3) Android-клиент (~6 мес): клиент тех же /api/*; reverse-proxy+TLS+bearer; позже FCM-push.
4) Стратегии/исследования отдельными итерациями после обкатки прода.

## 12. Pending на момент архива
- Применить патч preflight (container-aware: skip git, accept injected env) + VPS git pull/build/up; повторный preflight OK.
- Утром проверить cron_*.log и data/backups (в volume).
- Подтвердить локальные scanner/bot остановлены.

## 13. Команды быстрой проверки
python scripts/preflight.py; pytest -q; ruff check .;
python scripts/run_calibration.py; python scripts/run_backtest.py [--days 90 --symbols 0];
python scripts/prune_data.py; python scripts/backup_db.py;
docker compose ps; docker compose logs -f --tail=50; docker compose run --rm bot python scripts/preflight.py.

## 14. Правила для новой сессии
Отвечать по-русски, структурированно (таблицы/сценарии/вероятности/риски). Коммитить сразу после проверки.
Не доверять протухшим метрикам — пересчитывать. Перед деплоем preflight+CI. Секреты не писать в документ/чат.
Документ обновлять и коммитить (docs/CONTEXT.md) при смене состояния.