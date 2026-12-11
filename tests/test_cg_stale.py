"""При ошибке сети CoinGecko должен отдавать просроченный кэш, а не блокировать."""
import asyncio
import time

import bot.cg_scanner as cg


def test_stale_cache_on_timeout(monkeypatch):
    cg._live_cache["cg_x"] = {"data": {"market_data": {}}, "ts": time.time() - 9999}

    class Boom:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            raise cg.httpx.TimeoutException("timeout")

    monkeypatch.setattr(cg.httpx, "AsyncClient", lambda *a, **k: Boom())
    out = asyncio.run(cg.fetch_live_data("x"))
    assert out == {"market_data": {}}