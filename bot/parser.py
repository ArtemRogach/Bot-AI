from __future__ import annotations

import os
import sys
import json
import re
import asyncio
from pathlib import Path
from datetime import datetime
from typing import Optional, Dict, Any, List, TYPE_CHECKING

if TYPE_CHECKING:
    from playwright.async_api import Page, Browser

# === КОНФИГ ===
DROPSTAB_BASE = "https://dropstab.com"
PROJECT_DIR = Path(__file__).resolve().parent.parent
OUT_DIR = PROJECT_DIR / "log"
OUT_DIR.mkdir(parents=True, exist_ok=True)
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
PARSER_DEBUG = os.getenv("PARSER_DEBUG", "false").lower() in ("1", "true", "yes")

# Таймауты (мс)
TIMEOUT_NAVIGATE = 30000
TIMEOUT_WAIT = 15000

def log(msg: str):
    print(f"[INFO] {msg}")

def log_warn(msg: str):
    print(f"[WARN] {msg}")

def log_error(msg: str):
    print(f"[ERROR] {msg}")

def parse_number(text: str) -> Optional[float]:
    """Извлекает число из строки типа '$1.23M' или '1,234,567'."""
    if not text:
        return None
    text = str(text).strip().replace(',', '').replace('$', '').replace(' ', '')
    
    multipliers = {'K': 1e3, 'M': 1e6, 'B': 1e9, 'T': 1e12}
    
    match = re.match(r'^([\d.]+)\s*([KMBT]?)', text, re.I)
    if match:
        try:
            num = float(match.group(1))
            suffix = match.group(2).upper()
            return num * multipliers.get(suffix, 1)
        except ValueError:
            return None
    return None

async def extract_text_safe(element) -> str:
    """Безопасное извлечение текста из элемента (async API Playwright)."""
    if element is None:
        return ""
    try:
        text = await element.text_content()
        return text.strip() if text else ""
    except Exception:
        return ""

async def wait_for_content(page: Page, symbol: str, timeout: int = TIMEOUT_WAIT):
    """Ждём загрузки ключевых элементов страницы."""
    selectors = [
        f"h1:has-text('{symbol}')",
        "[class*='price']",
        "[class*='market-cap']",
        "[class*='fdv']",
        "table",
        "[class*='metric']",
    ]
    
    for selector in selectors:
        try:
            await page.wait_for_selector(selector, timeout=timeout, state="attached")
        except:
            pass  # Не критично, если какой-то селектор не найден

async def parse_coin_page(page: Page, symbol: str) -> Dict[str, Any]:
    """Парсит страницу монеты и извлекает метрики."""
    result = {
        "symbol": symbol.upper(),
        "name": None,
        "price": None,
        "market_cap": None,
        "fdv": None,
        "volume_24h": None,
        "circulating_supply": None,
        "total_supply": None,
        "next_unlock": None,
        "vesting_info": None,
        "raw_selectors": {}
    }
    
    try:
        # === Название ===
        name_el = await page.query_selector("h1")
        if name_el:
            result["name"] = await extract_text_safe(name_el)
            log(f"✓ Название: {result['name']}")
        
        # === Цена ===
        price_selectors = [
            "[class*='price']",
            "[data-testid*='price']",
            ".token-price",
            ".current-price",
        ]
        for sel in price_selectors:
            el = await page.query_selector(sel)
            if el:
                text = await extract_text_safe(el)
                result["price"] = parse_number(text)
                result["raw_selectors"]["price"] = text
                if result["price"]:
                    log(f"✓ Цена: ${result['price']:,.6f}")
                    break
        
        # === Метрики: ищем в таблицах ===
        tables = await page.query_selector_all("table")
        log(f"📊 Найдено таблиц: {len(tables)}")
        
        patterns = {
            'market_cap': re.compile(r'market\s*cap|market\s*capitalization', re.I),
            'fdv': re.compile(r'\bfdv\b|fully\s*diluted', re.I),
            'volume': re.compile(r'volume.*24h|24h.*volume|trading\s*volume', re.I),
            'circulating': re.compile(r'circulating.*supply', re.I),
            'total': re.compile(r'total.*supply|max.*supply', re.I),
        }
        
        for table in tables:
            rows = await table.query_selector_all("tr")
            for row in rows:
                cells = await row.query_selector_all("td, th")
                if len(cells) >= 2:
                    label = (await extract_text_safe(cells[0])).lower()
                    value = await extract_text_safe(cells[1])
                    
                    for key, pattern in patterns.items():
                        if pattern.search(label) and result.get(key) is None:
                            parsed = parse_number(value)
                            if parsed is not None:
                                result[key] = parsed
                                result["raw_selectors"][key] = value
                                log(f"✓ {key}: {value} → {parsed}")
        
        # === Метрики: ищем в карточках/дивах ===
        metric_divs = await page.query_selector_all("[class*='metric'], [class*='stat'], [class*='info-item'], [class*='data-point']")
        log(f"📦 Найдено metric-дивов: {len(metric_divs)}")
        
        for div in metric_divs:
            text = await extract_text_safe(div)
            for key, pattern in patterns.items():
                if pattern.search(text) and result.get(key) is None:
                    match = re.search(r'[\$]?([\d,.]+[KMBT]?)', text, re.I)
                    if match:
                        parsed = parse_number(match.group(1))
                        if parsed is not None:
                            result[key] = parsed
                            result["raw_selectors"][key + "_div"] = text
                            log(f"✓ {key} (div): {parsed}")
        
        # === Разлоки / Вестинг ===
        unlock_keywords = ['unlock', 'vesting', 'token release', 'cliff', 'schedule']
        for keyword in unlock_keywords:
            # Ищем элементы, содержащие ключевое слово
            elements = await page.query_selector_all(f"text=/{keyword}/i")
            for el in elements:
                parent_handle = await el.evaluate_handle("e => e.closest('div, section, article, li')")
                parent = parent_handle.as_element()  # JSHandle → ElementHandle или None
                if parent:
                    text = await extract_text_safe(parent)
                    
                    # Ищем дату
                    date_patterns = [
                        r'(\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{4})',
                        r'(\d{4}-\d{2}-\d{2})',
                        r'([A-Z][a-z]+\s+\d{1,2},?\s+\d{4})',
                    ]
                    for dp in date_patterns:
                        date_match = re.search(dp, text, re.I)
                        if date_match:
                            result["next_unlock"] = {
                                "date": date_match.group(1),
                                "context": text[:200].strip(),
                                "source": keyword
                            }
                            log(f"✓ Next unlock: {result['next_unlock']['date']}")
                            break
                    
                    # Ищем сумму
                    amount_match = re.search(r'[\$]?([\d,.]+[KMBT]?)', text)
                    if amount_match and not result.get("vesting_info"):
                        result["vesting_info"] = {
                            "amount": amount_match.group(1),
                            "context": text[:200].strip(),
                            "source": keyword
                        }
                        log(f"✓ Vesting amount: {result['vesting_info']['amount']}")
                    break
            if result.get("next_unlock") or result.get("vesting_info"):
                break
        
        # Если не нашли через ключевые слова — ищем по классам
        if not result.get("next_unlock"):
            unlock_sections = await page.query_selector_all("[class*='unlock'], [class*='vesting'], [class*='tokenomics']")
            for sec in unlock_sections:
                text = await extract_text_safe(sec)
                if text:
                    date_match = re.search(r'(\d{4}-\d{2}-\d{2}|\d{1,2}\s+\w+\s+\d{4})', text)
                    if date_match:
                        result["next_unlock"] = {
                            "date": date_match.group(1),
                            "context": text[:150].strip(),
                            "source": "class_scan"
                        }
                        break
        
    except Exception as e:
        log_error(f"Ошибка парсинга: {e}")
        import traceback
        traceback.print_exc()
    
    return result

def format_result(data: Dict) -> str:
    """Форматирует результат для вывода."""
    lines = [f"\n{'='*70}", f"📊 DropStab (Playwright): {data['symbol']}", f"{'='*70}"]
    
    if data.get("name"):
        lines.append(f"   Название: {data['name']}")
    if data.get("price"):
        lines.append(f"   💵 Цена: ${data['price']:,.6f}")
    if data.get("market_cap"):
        val = data["market_cap"]
        suffix = "B" if val >= 1e9 else "M" if val >= 1e6 else "K" if val >= 1e3 else ""
        divisor = 1e9 if val >= 1e9 else 1e6 if val >= 1e6 else 1e3 if val >= 1e3 else 1
        lines.append(f"   📈 Market Cap: ${val/divisor:.2f}{suffix}")
    if data.get("fdv"):
        val = data["fdv"]
        suffix = "B" if val >= 1e9 else "M" if val >= 1e6 else "K" if val >= 1e3 else ""
        divisor = 1e9 if val >= 1e9 else 1e6 if val >= 1e6 else 1e3 if val >= 1e3 else 1
        lines.append(f"   📉 FDV: ${val/divisor:.2f}{suffix}")
        if data.get("market_cap") and data["fdv"] > 0:
            ratio = (data["market_cap"] / data["fdv"]) * 100
            lines.append(f"   📊 MC/FDV Ratio: {ratio:.1f}%")
    if data.get("volume_24h"):
        lines.append(f"   💧 Volume 24h: ${data['volume_24h']:,.0f}")
    if data.get("circulating_supply"):
        lines.append(f"   🔄 Circulating: {data['circulating_supply']:,.0f}")
    if data.get("total_supply"):
        lines.append(f"   📦 Total Supply: {data['total_supply']:,.0f}")
    
    lines.append(f"\n🔓 Next Unlock:")
    if data.get("next_unlock"):
        nu = data["next_unlock"]
        lines.append(f"   📅 {nu.get('date', 'N/A')}")
        if nu.get('context'):
            lines.append(f"   ℹ️ {nu['context'][:100]}...")
    else:
        lines.append("   — No data found")
    
    lines.append(f"🔒 Vesting Info:")
    if data.get("vesting_info"):
        vi = data["vesting_info"]
        lines.append(f"   💰 {vi.get('amount', 'N/A')}")
        if vi.get('context'):
            lines.append(f"   ℹ️ {vi['context'][:100]}...")
    else:
        lines.append("   — No data found")
    
    lines.append(f"{'='*70}\n")
    return "\n".join(lines)

async def main(symbol: str = "FOLKS", headless: bool = True):
    print(f"🚀 DropStab Parser (Playwright)")
    print(f"🔍 Symbol: {symbol}")
    print(f"🌐 Headless: {headless}")

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        log_error("Playwright не установлен.")
        log_error(
            "Установите: pip install -r requirements-parser.txt && playwright install chromium"
        )
        return None
    
    async with async_playwright() as p:
        # Запускаем браузер
        browser: Browser = await p.chromium.launch(
            headless=headless,
            args=['--no-sandbox', '--disable-setuid-sandbox']
        )
        
        # Создаём контекст с эмуляцией десктопа
        context = await browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1920, "height": 1080},
            locale="en-US",
            timezone_id="UTC"
        )
        
        page = await context.new_page()
        
        try:
            # Формируем URL
            clean_symbol = symbol.upper().strip()
            url = f"{DROPSTAB_BASE}/coins/{clean_symbol.lower()}"
            
            log(f"📡 Навигация: {url}")
            
            # Переходим на страницу
            response = await page.goto(url, timeout=TIMEOUT_NAVIGATE, wait_until="networkidle")
            
            if not response or response.status != 200:
                log_error(f"HTTP {response.status if response else 'N/A'}")
                return None
            
            log(f"✅ Статус: {response.status}")
            
            # Ждём загрузки контента
            log("⏳ Ожидание рендеринга...")
            await wait_for_content(page, clean_symbol)
            
            # Дополнительная пауза для динамических элементов
            await asyncio.sleep(2)
            
            # Сохраняем полный HTML для отладки
            if PARSER_DEBUG:
                html = await page.content()
                html_file = OUT_DIR / f"dropstab_{clean_symbol.lower()}_playwright.html"
                with open(html_file, "w", encoding="utf-8") as f:
                    f.write(html)
                log(f"💾 HTML сохранён: {html_file}")

                screenshot_file = OUT_DIR / f"dropstab_{clean_symbol.lower()}_screenshot.png"
                await page.screenshot(path=str(screenshot_file), full_page=True)
                log(f"📸 Скриншот: {screenshot_file}")
            
            # Парсим данные
            log("🔍 Парсинг данных...")
            data = await parse_coin_page(page, clean_symbol)
            
            # Выводим результат
            print(format_result(data))
            
            # Сохраняем JSON
            if PARSER_DEBUG:
                json_file = PROJECT_DIR / f"dropstab_{clean_symbol.lower()}_parsed.json"
                with open(json_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False, default=str)
                log(f"💾 JSON: {json_file}")
            
            return data
            
        except Exception as e:
            log_error(f"Критическая ошибка: {e}")
            import traceback
            traceback.print_exc()
            
            # Сохраняем ошибку в файл
            if PARSER_DEBUG:
                error_file = PROJECT_DIR / f"dropstab_{symbol.lower()}_error.txt"
                with open(error_file, "w") as f:
                    f.write(str(e))
                    traceback.print_exc(file=f)
                log(f"💾 Ошибка сохранена: {error_file}")
            
        finally:
            await context.close()
            await browser.close()
            log("🔚 Браузер закрыт")

if __name__ == "__main__":
    symbol = sys.argv[1] if len(sys.argv) > 1 else "FOLKS"
    headless = "--visible" not in sys.argv
    
    try:
        result = asyncio.run(main(symbol, headless=headless))
        
        if result and (result.get("market_cap") or result.get("fdv")):
            print("🎉 УСПЕХ: Данные получены через Playwright!")
            print("💡 Для интеграции используйте: result['market_cap'], result['fdv'], result['next_unlock']")
        else:
            print("⚠️ Данные не найдены")
            print("💡 Проверьте сохранённый HTML и скриншот")
            print(f"💡 Попробуйте с видимым браузером: python {sys.argv[0]} {symbol} --visible")
            
    except KeyboardInterrupt:
        print("\n⚠️ Прервано пользователем")
    except Exception as e:
        print(f"\n❌ Критическая ошибка: {e}")
        sys.exit(1)
