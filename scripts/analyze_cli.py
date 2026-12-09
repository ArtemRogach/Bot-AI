"""CLI-анализ без Discord: python scripts/analyze_cli.py BTC [комментарий]"""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
load_dotenv(ROOT / ".env")
from bot.agent_client import query_agent


async def main():
    sym = sys.argv[1] if len(sys.argv) > 1 else "BTC"
    note = " ".join(sys.argv[2:]) or None
    res = await query_agent(sym, note)
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())