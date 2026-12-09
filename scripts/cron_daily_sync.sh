#!/usr/bin/env bash
# Ежедневная синхронизация маппинга тикер → CoinGecko ID.
# Пример crontab (03:00): 0 3 * * * /opt/Bot-AI/scripts/cron_daily_sync.sh
# Пути переопределяются: PROJECT_DIR=... VENV_DIR=... ./cron_daily_sync.sh

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${PROJECT_DIR:-$(dirname "$SCRIPT_DIR")}"
VENV_DIR="${VENV_DIR:-$PROJECT_DIR/venv}"
LOG_FILE="$PROJECT_DIR/logs/sync_daily.log"

mkdir -p "$(dirname "$LOG_FILE")"

echo "[$(date '+%F %T')] 🚀 Запуск синхронизации (project: $PROJECT_DIR)" >> "$LOG_FILE"

source "$VENV_DIR/bin/activate"
cd "$PROJECT_DIR"

python -m bot.data_sync.sync_mapping >> "$LOG_FILE" 2>&1

echo "[$(date '+%F %T')] ✅ Синхронизация завершена" >> "$LOG_FILE"