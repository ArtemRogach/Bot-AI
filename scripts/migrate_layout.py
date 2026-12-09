"""Раскладывает проект: bot/, config/, log/. git mv + rewrite импортов.
Пути-константы правятся вручную по чек-листу после запуска.
"""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def git(*args):
    subprocess.run(["git", *args], cwd=ROOT, check=True)


MOVES = [
    ("WebSocketWatcher.py", "bot/scanner.py"),
    ("advanced_metrics.py", "bot/advanced_metrics.py"),
    ("agent_client.py", "bot/agent_client.py"),
    ("cg_scanner.py", "bot/cg_scanner.py"),
    ("token_classifier.py", "bot/token_classifier.py"),
    ("discord_agent_bot.py", "bot/discord_agent_bot.py"),
    ("parser.py", "bot/parser.py"),
    ("signal_journal.py", "bot/signal_journal.py"),
    ("vesting_client.py", "bot/vesting_client.py"),
    ("config.toml", "config/config.toml"),
]
REL_RULES = [
    (r"^from signal_journal import", "from .signal_journal import"),
    (r"^from cg_scanner import", "from .cg_scanner import"),
    (r"^from advanced_metrics import", "from .advanced_metrics import"),
    (r"^from token_classifier import", "from .token_classifier import"),
    (r"^from data_sync\.cache_manager import", "from .data_sync.cache_manager import"),
    (r"^from vesting_client import", "from .vesting_client import"),
    (r"^from agent_client import", "from .agent_client import"),
    (r"^(\s*)import parser as dropstab_parser", r"\1from . import parser as dropstab_parser"),
]
ABS_RULES = [
    (r"^from advanced_metrics import", "from bot.advanced_metrics import"),
    (r"^from agent_client import", "from bot.agent_client import"),
]


def rewrite(rel, rules):
    p = ROOT / rel
    src = p.read_text(encoding="utf-8")
    for pat, rep in rules:
        src = re.sub(pat, rep, src, flags=re.MULTILINE)
    p.write_text(src, encoding="utf-8")


def main():
    (ROOT / "bot").mkdir(exist_ok=True)
    (ROOT / "bot" / "__init__.py").write_text("", encoding="utf-8")
    (ROOT / "log").mkdir(exist_ok=True)
    git("add", "bot/__init__.py")
    for src, dst in MOVES:
        if (ROOT / src).exists():
            git("mv", src, dst)
    if (ROOT / "data_sync").exists():
        git("mv", "data_sync", "bot/data_sync")
    for p in (ROOT / "bot").glob("*.py"):
        rewrite(p.relative_to(ROOT).as_posix(), REL_RULES)
    rewrite("bot/data_sync/sync_mapping.py",
            [(r"^from data_sync\.cache_manager import", "from .cache_manager import")])
    for sub in ("scripts", "tests"):
        for p in (ROOT / sub).glob("*.py"):
            rewrite(p.relative_to(ROOT).as_posix(), ABS_RULES)
    (ROOT / "run_scanner.py").write_text(
        "import runpy\nrunpy.run_module('bot.scanner', run_name='__main__')\n", encoding="utf-8")
    (ROOT / "run_bot.py").write_text(
        "import runpy\nrunpy.run_module('bot.discord_agent_bot', run_name='__main__')\n", encoding="utf-8")
    gi = ROOT / ".gitignore"
    txt = gi.read_text(encoding="utf-8")
    if "log/" not in txt:
        gi.write_text(txt + "\n# Logs dir\nlog/\n", encoding="utf-8")
    print("OK layout migrated; правьте пути-константы по чек-листу")


if __name__ == "__main__":
    main()