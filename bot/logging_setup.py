"""Единая настройка логов: консоль — текст, файл — JSON-lines."""
import json
import logging
import sys
from logging.handlers import RotatingFileHandler
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def setup_logging(logfile: str, level=logging.INFO):
    log_dir = ROOT / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    fileh = RotatingFileHandler(log_dir / logfile, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    fileh.setFormatter(JsonFormatter())
    root.addHandler(console)
    root.addHandler(fileh)