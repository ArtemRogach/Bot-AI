"""Предполётная проверка перед деплоем: python scripts/preflight.py"""
import importlib
import py_compile
import sqlite3
import subprocess
import sys
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

results = []


def check(name, fn):
    try:
        ok, detail = fn()
    except Exception as e:
        ok, detail = False, f"{type(e).__name__}: {e}"
    results.append((name, ok, detail))


def compile_all():
    n = 0
    for p in (list(ROOT.glob("bot/**/*.py")) + list(ROOT.glob("scripts/*.py"))
              + list(ROOT.glob("tests/*.py")) + list(ROOT.glob("run_*.py"))):
        py_compile.compile(str(p), doraise=True); n += 1
    return True, f"{n} files"


def imports():
    mods = ["bot.scanner", "bot.advanced_metrics", "bot.agent_client", "bot.cg_scanner",
            "bot.token_classifier", "bot.signal_journal", "bot.calibration", "bot.backtest",
            "bot.vesting_client", "bot.parser", "bot.logging_setup", "bot.api",
            "bot.data_sync.cache_manager", "bot.data_sync.sync_mapping"]
    for m in mods:
        importlib.import_module(m)
    return True, f"{len(mods)} modules"


def tables():
    need = {"data/signals.db": ["signals"], "data/cache.db": ["cg_mapping"]}
    missing = []
    for rel, tabs in need.items():
        p = ROOT / rel
        if not p.exists():
            missing.append(rel); continue
        with sqlite3.connect(str(p)) as c:
            have = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
            missing += [f"{rel}:{t}" for t in tabs if t not in have]
    return (not missing), ("ok" if not missing else ",".join(missing))


def api():
    from fastapi.testclient import TestClient
    import bot.api as api
    api.API_TOKEN = ""
    cl = TestClient(api.app)
    for ep in ("/api/health", "/api/signals", "/api/stats/calibration", "/api/stats/backtest", "/api/stats/summary"):
        r = cl.get(ep)
        if r.status_code != 200:
            return False, f"{ep}->{r.status_code}"
    return True, "5 endpoints 200"


def git_clean():
    import shutil
    if shutil.which("git") is None:
        return True, "skipped (no git in container)"
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    bad = [f for f in out if f.endswith((".env", ".db", ".log", ".bak"))
           or f.startswith(("data/", "log/", "logs/")) or ".venv" in f]
    return (not bad), ("ok" if not bad else ",".join(bad[:5]))


def files():
    need = ["config/config.toml", "config/token_overrides.toml", ".env.example", "requirements.txt",
            "requirements.lock", "Dockerfile", "docker-compose.yml", "DEPLOY.md", "USAGE.txt"]
    missing = [f for f in need if not (ROOT / f).exists()]
    return (not missing), ("ok" if not missing else ",".join(missing))


def env():
    if (ROOT / ".env").exists():
        return True, ".env present"
    if os.getenv("DISCORD_BOT_TOKEN") or os.getenv("DASHSCOPE_API_KEY"):
        return True, "env vars injected (container)"
    return True, "WARN: no .env and no env vars (бот не стартует)"


check("compile", compile_all)
check("imports", imports)
check("db tables", tables)
check("api", api)
check("git clean", git_clean)
check("files", files)
check("env", env)

print(f"{'check':<12}{'status':<8}detail")
fails = 0
for name, ok, detail in results:
    st = "PASS" if ok else "FAIL"
    if not ok:
        fails += 1
    print(f"{name:<12}{st:<8}{detail}")
print("PREFLIGHT", "OK" if fails == 0 else f"{fails} FAIL")
sys.exit(1 if fails else 0)