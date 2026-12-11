"""Пересчёт калибровки: python scripts/run_calibration.py"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot.calibration import run

stats = asyncio.run(run())
for (g, h), s in sorted(stats.items()):
    print(f"{g:<28}{h:>3}h  n={s['n']:>4} hits={s['hits']:>4} "
          f"hit={s['hits']/s['n']*100:5.1f}%  exp={s['expectancy']:+.2f}%")
if not stats:
    print("Нет сигналов, достигших горизонт.")