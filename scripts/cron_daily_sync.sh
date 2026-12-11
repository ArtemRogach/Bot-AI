#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${PROJECT_DIR:-$(dirname "$SCRIPT_DIR")}"
VENV_DIR="${VENV_DIR:-$PROJECT_DIR/venv}"
LOG_DIR="$PROJECT_DIR/logs"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/sync_$(date +%F).log"

source "$VENV_DIR/bin/activate"
cd "$PROJECT_DIR"
echo "[$(date '+%F %T')] start" >> "$LOG_FILE"
python -m bot.data_sync.sync_mapping >> "$LOG_FILE" 2>&1
echo "[$(date '+%F %T')] done" >> "$LOG_FILE"