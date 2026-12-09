import time
import logging
import os
import threading
from datetime import datetime

import config
import pandas as pd
import ta
import requests
from pybit.unified_trading import HTTP
from concurrent.futures import ThreadPoolExecutor, as_completed
from .signal_journal import log_signal
try:
    import tomllib          # Python 3.11+
except ModuleNotFoundError:
    try:
        import tomli as tomllib  # Python 3.10 и ниже: pip install tomli
    except ModuleNotFoundError:
        print("Ошибка: установите tomli → pip install tomli")
        exit(1)
from pathlib import Path

# ===== ПОДДЕРЖКА .env =====
try:
    from dotenv import load_dotenv
except ImportError:
    print("Предупреждение: python-dotenv не установлен, переменные окружения читаются напрямую из системы")
    def load_dotenv(*args, **kwargs):
        pass

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

# ===== НАСТРОЙКИ =====
BYBIT_API_KEY       = os.getenv("BYBIT_API_KEY")
BYBIT_API_SECRET    = os.getenv("BYBIT_API_SECRET")
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL")
IS_TESTNET = os.getenv("BYBIT_TESTNET", "False").lower() in ("true", "1", "yes")

# ===== ПРОВЕРКА ПОДКЛЮЧЕНИЯ К BYBIT =====
if not BYBIT_API_KEY or not BYBIT_API_SECRET:
    print("Предупреждение: ключи Bybit не заданы → публичные эндпоинты без авторизации")
    print("Если задаёте ключи — только read-only, без прав на торговлю и вывод")
    BYBIT_API_KEY = None
    BYBIT_API_SECRET = None

# ===== ПРОВЕРКА ПОДКЛЮЧЕНИЯ К DISCORD =====
if not DISCORD_WEBHOOK_URL:
    print("Предупреждение: DISCORD_WEBHOOK_URL не указан → уведомления в Discord отключены")

# ===== ПОДТЯГИВАЕМ ПЕРЕМЕННЫЕ ИЗ КОНФИГА =====
CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "config.toml"
try:
    with open(CONFIG_PATH, "rb") as f:
        config = tomllib.load(f)
except FileNotFoundError:
    print(f"Конфиг не найден: {CONFIG_PATH}")
    exit(1)
except tomllib.TOMLDecodeError as e:
    print(f"Ошибка в файле config.toml: {e}")
    exit(1)

RSI_PERIOD       = config.get("rsi", {}).get("period", 14)
RSI_UPPER        = config.get("rsi", {}).get("upper", 70)
RSI_LOWER        = config.get("rsi", {}).get("lower", 30)

MIN_TURNOVER     = config.get("filters", {}).get("min_turnover_usd", 1_000_000.0)
MIN_CANDLE_VOL   = config.get("filters", {}).get("min_candle_volume_usdt", 50_000.0)
MIN_DELTA_24H    = config.get("filters", {}).get("min_abs_delta_24h_pct", 5.0)

POLL_INTERVAL    = config.get("scanner", {}).get("poll_interval_seconds", 3600)
TIMEFRAME        = config.get("scanner", {}).get("timeframe_minutes", "240")
CANDLE_LIMIT     = config.get("scanner", {}).get("candle_limit", 150)
MAX_WORKERS      = config.get("scanner", {}).get("max_workers", 10)

# ===== ПРОВЕРКА MAX_WORKERS =====
if not isinstance(MAX_WORKERS, int) or MAX_WORKERS < 1:
    MAX_WORKERS = 10
    print("MAX_WORKERS исправлен на 10")

# ===== ЛОГИРОВАНИЕ =====
_LOG_DIR = Path(__file__).resolve().parent.parent / "log"
_LOG_DIR.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(_LOG_DIR / "rsi_monitor.log", encoding="utf-8"), logging.StreamHandler()]
)

# ===== THREAD-LOCAL КЛИЕНТ BYBIT =====
# Каждый поток получает свой экземпляр HTTP-клиента,
# что исключает гонки при параллельных запросах.
_thread_local = threading.local()


def get_thread_client() -> HTTP:
    """Возвращает клиент Bybit, привязанный к текущему потоку."""
    if not hasattr(_thread_local, "client"):
        _thread_local.client = HTTP(
            testnet=IS_TESTNET,
            api_key=BYBIT_API_KEY,
            api_secret=BYBIT_API_SECRET,
        )
    return _thread_local.client


def init_client() -> HTTP:
    """Создаёт клиент для основного потока (загрузка тикеров)."""
    try:
        return HTTP(testnet=IS_TESTNET, api_key=BYBIT_API_KEY, api_secret=BYBIT_API_SECRET)
    except Exception as e:
        logging.error(f"Ошибка создания клиента: {e}")
        raise


#===== DISCORD =====
def _pack_fields(lines, max_chars=1000):
    """Режет строки на чанки <= max_chars (лимит поля embed 1024 с учётом fences)."""
    fields, cur, cur_len = [], [], 0
    for line in lines:
        if cur and cur_len + len(line) + 1 > max_chars:
            fields.append("\n".join(cur))
            cur, cur_len = [], 0
        cur.append(line)
        cur_len += len(line) + 1
    if cur:
        fields.append("\n".join(cur))
    return fields


def send_discord_embed(signals, now_str):
    """Одно embed-сообщение: группы 📈/📉 полями; при переполнении — несколько embed."""
    if not DISCORD_WEBHOOK_URL:
        logging.info("Discord webhook не настроен — embed не отправлен")
        return

    over = sorted(s for s in signals if s.startswith("📈"))
    under = sorted(s for s in signals if s.startswith("📉"))
    fields = []
    for name, lines in (("📈 Перекупленность", over), ("📉 Перепроданность", under)):
        if not lines:
            continue
        chunks = _pack_fields(lines)
        multi = len(chunks) > 1
        for i, chunk in enumerate(chunks, 1):
            suffix = f" · часть {i}/{len(chunks)}" if multi else ""
            fields.append({
                "name": f"{name} ({len(lines)}){suffix}",
                "value": f"```\n{chunk}\n```",
                "inline": False,
            })

    embeds, cur_fields, cur_chars = [], [], 0
    for f in fields:
        fchars = len(f["name"]) + len(f["value"])
        if cur_fields and (len(cur_fields) >= 25 or cur_chars + fchars > 5500):
            embeds.append(cur_fields)
            cur_fields, cur_chars = [], 0
        cur_fields.append(f)
        cur_chars += fchars
    if cur_fields:
        embeds.append(cur_fields)

    for idx, ef in enumerate(embeds, 1):
        title = f"RSI 4h сканер • {now_str} • сигналов: {len(signals)}"
        if len(embeds) > 1:
            title += f" • embed {idx}/{len(embeds)}"
        payload = {
            "embeds": [{
                "title": title,
                "color": 0xF39C12,
                "fields": ef,
                "footer": {"text": "Не фин. совет"},
            }],
            "username": "RSI 4h Scanner",
            "avatar_url": "https://i.imgur.com/4M34hi2.png",
        }
        for attempt in range(1, 4):
            try:
                r = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=20)
                r.raise_for_status()
                logging.info(f"✅ embed {idx}/{len(embeds)} отправлен ({len(ef)} полей)")
                break
            except requests.RequestException as e:
                if attempt == 3:
                    logging.error(f"❌ embed {idx} не отправлен (3 попытки): {e}")
                else:
                    logging.warning(f"⚠️ embed {idx}, попытка {attempt}: {e}; retry через {2*attempt}s")
                    time.sleep(2 * attempt)

# ===== RSI =====

def calculate_rsi(close: pd.Series, period: int = 14) -> float:
    """Вычисляет последнее значение RSI. Возвращает nan при нехватке данных."""
    if len(close) < period:
        return float("nan")
    try:
        rsi_series = ta.momentum.RSIIndicator(close=close, window=period).rsi()
        val = rsi_series.iloc[-1]
        return float(val) if not pd.isna(val) else float("nan")
    except Exception as e:
        logging.error(f"RSI calc error: {e}")
        return float("nan")

def fmt_price_adaptive(p: float) -> str:
    """Адаптивная точность цены: >=1c -> 4 знака, дешевле -> 6/8/10."""
    if p is None:
        return "—"
    if p < 0.000001:
        return f"{p:.10f}"
    if p < 0.0001:
        return f"{p:.8f}"
    if p < 0.01:
        return f"{p:.6f}"
    return f"{p:.4f}"

def _drop_unclosed(df: pd.DataFrame, interval_minutes: int) -> pd.DataFrame:
    """Отбрасывает незакрытую последнюю свечу."""
    if df is None or df.empty:
        return df
    last_ts = int(df["ts"].iloc[-1])
    if time.time() * 1000 < last_ts + interval_minutes * 60 * 1000:
        return df.iloc[:-1].copy()
    return df


def seconds_to_next_close(interval_minutes: int, delay_seconds: int = 30) -> float:
    """Секунды до следующей границы свечи + задержка на финализацию данных биржей."""
    interval = interval_minutes * 60
    now = time.time()
    next_boundary = (int(now) // interval + 1) * interval
    return max(1.0, next_boundary + delay_seconds - now)

# ===== ТИКЕРЫ =====

def fetch_high_volume_tickers(client: HTTP) -> dict:
    """Загружает все linear-тикеры и фильтрует по обороту."""
    try:
        resp = client.get_tickers(category="linear")
        if resp.get("retCode") != 0:
            logging.error(f"Bybit error: {resp.get('retMsg')}")
            return {}

        tickers: dict = {}
        for item in resp["result"]["list"]:
            symbol = item.get("symbol", "")
            if not symbol.endswith("USDT"):
                continue
            try:
                vol24 = float(item.get("turnover24h", "0"))
            except (ValueError, TypeError):
                continue
            if vol24 >= MIN_TURNOVER:
                tickers[symbol] = item

        logging.info(
            f"Загружено {len(resp['result']['list'])} тикеров | "
            f"отобрано {len(tickers)} >= ${MIN_TURNOVER:,.0f}"
        )
        return tickers

    except Exception as e:
        logging.error(f"Ошибка загрузки тикеров: {e}")
        return {}


# ===== KLINES =====

def get_klines(client: HTTP, symbol: str) -> pd.DataFrame | None:
    """Загружает OHLCV-свечи и рассчитывает ATR. Возвращает None при ошибке."""
    try:
        _throttle()
        r = client.get_kline(
            category="linear",
            symbol=symbol,
            interval=TIMEFRAME,
            limit=CANDLE_LIMIT,
        )
        rows = r.get("result", {}).get("list", [])
        if len(rows) < 30:
            return None

        rows.reverse()
        df = pd.DataFrame(rows, columns=["ts", "o", "h", "l", "c", "v", "turnover"])

        df["open"]     = pd.to_numeric(df["o"],        errors="coerce")
        df["high"]     = pd.to_numeric(df["h"],        errors="coerce")
        df["low"]      = pd.to_numeric(df["l"],        errors="coerce")
        df["close"]    = pd.to_numeric(df["c"],        errors="coerce")
        df["vol_usdt"] = pd.to_numeric(df["turnover"], errors="coerce")

        if df[["open", "high", "low", "close"]].isna().any().any():
            return None

        df = _drop_unclosed(df, int(TIMEFRAME))
        if len(df) < 30:
            return None

        df["atr"] = ta.volatility.AverageTrueRange(
            high=df["high"],
            low=df["low"],
            close=df["close"],
            window=14,
        ).average_true_range()

        if pd.isna(df["atr"].iloc[-1]):
            return None

        return df

    except Exception as e:
        logging.debug(f"Klines {symbol} → {e}")
        return None


# ===== ОБРАБОТКА ОДНОГО СИМВОЛА =====

def process_symbol(symbol: str, tickers_dict: dict) -> tuple[str, str | None, str]:
    """
    Выполняется в отдельном потоке.
    Использует thread-local клиент, поэтому потокобезопасна.

    Возвращает: (symbol, signal_text | None, status_message)
    """
    client = get_thread_client()

    try:
        df = get_klines(client, symbol)
        if df is None:
            return symbol, None, "no data / too few candles"

        last_vol = df["vol_usdt"].iloc[-1]
        if last_vol < MIN_CANDLE_VOL:
            return symbol, None, "low candle volume"

        ticker = tickers_dict.get(symbol)
        if not ticker:
            return symbol, None, "ticker not found"

        try:
            delta_24h = float(ticker.get("price24hPcnt", "0")) * 100
        except (ValueError, TypeError):
            return symbol, None, "invalid delta"

        if abs(delta_24h) < MIN_DELTA_24H:
            return symbol, None, "small 24h change"

        rsi = calculate_rsi(df["close"], RSI_PERIOD)
        if pd.isna(rsi):
            return symbol, None, "rsi nan"

        atr_last = df["atr"].iloc[-1]
        current_price = df["close"].iloc[-1]
        atr_percent = (atr_last / current_price * 100) if current_price > 0 else 0.0

        try:
            funding = float(ticker.get("fundingRate", 0)) * 100
        except (ValueError, TypeError):
            funding = 0.0
        try:
            live_price = float(ticker.get("lastPrice", 0)) or float(current_price)
        except (ValueError, TypeError):
            live_price = float(current_price)

        emoji = ""
        if rsi > RSI_UPPER:
            emoji = "📈"
        elif rsi < RSI_LOWER:
            emoji = "📉"

        if emoji:
            # Одна строка — и для консоли, и для Discord (моноширинный блок)
            signal = (f"{emoji} {symbol:<12} │ RSI {rsi:5.1f} │ ∆24h {delta_24h:+7.2f}% "
                      f"│ Fund {funding:+.2f}% │ Price {fmt_price_adaptive(live_price)}")
            log_signal(
                source="scanner", symbol=symbol, timeframe=TIMEFRAME,
                price=float(current_price), rsi=float(rsi), atr_pct=float(atr_percent),
                delta_24h=float(delta_24h),
                recommendation="RSI_OVERBOUGHT" if rsi > RSI_UPPER else "RSI_OVERSOLD",
            )
            print(f"  {signal}")
            return symbol, signal, "signal"

        return symbol, None, "no signal"

    except Exception as e:
        return symbol, None, f"exception: {e}"

_rate_lock = threading.Lock()
_last_req = [0.0]
REQUEST_GAP = config.get("scanner", {}).get("request_gap_seconds", 0.05)


def _throttle():
    """Глобальный интервал между запросами к Bybit (~20 req/s) против ErrCode 10006."""
    with _rate_lock:
        wait = _last_req[0] + REQUEST_GAP - time.time()
        if wait > 0:
            time.sleep(wait)
        _last_req[0] = time.time()

# ===== ГЛАВНЫЙ ЦИКЛ =====
def main() -> None:
    # Клиент основного потока — только для загрузки тикеров
    main_client = init_client()
    print("RSI 4h сканер (параллельная версия) | пары ≥ $1M 24h | уведомления в Discord")
    cycle = 0
    while True:
        cycle += 1
        ts_start = time.time()
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        tickers_dict = fetch_high_volume_tickers(main_client)
        if not tickers_dict:
            print("   Не удалось загрузить тикеры → пауза 5 мин")
            time.sleep(300)
            continue

        symbols = list(tickers_dict.keys())

        signals: list[str] = []

        start_process = time.time()
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = {
                executor.submit(process_symbol, symbol, tickers_dict): symbol
                for symbol in symbols
            }
            for future in as_completed(futures):
                symbol, signal, status = future.result()
                if signal:
                    signals.append(signal)
                elif status.startswith("exception"):
                    logging.error(f"{symbol} → {status}")

        elapsed_process = time.time() - start_process

        if signals:
            send_discord_embed(signals, now_str)
        else:
            print("   Нет активных сигналов")

        elapsed = time.time() - ts_start
        wait = seconds_to_next_close(int(TIMEFRAME), delay_seconds=30)
        m, s = divmod(int(wait), 60)

        # Соединенный вывод
        print(f"\n   Обработано за {elapsed_process:.1f} с • Цикл: {elapsed:.0f} с → следующий через {m:2d} мин {s:02d} с")

        if wait > 0:
            time.sleep(wait)

if __name__ == "__main__":
    main()

# ===== РАБОТА СКРИПТА =====
"""
1. Запрос всех тикеров → отбор по обороту ≥ $1M     (fetch_high_volume_tickers)
2. Для каждой пары (параллельно):                    (process_symbol, thread-local клиент)
   - Загрузить 150 × 4h свечей                       (get_klines)
   - Посчитать ATR
   - Проверить объём последней свечи ≥ $50k
   - Проверить |∆ цены 24h| ≥ 5%
   - Посчитать RSI(14)
   - Если RSI > 70 или < 30 → добавить в список сигналов
3. Если сигналы есть → отправить одно общее сообщение в Discord
4. Подождать оставшееся время до следующего цикла
"""

