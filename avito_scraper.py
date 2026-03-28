#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Avito Business Scraper — Скрейпер объявлений "Готовый бизнес" с Avito (Краснодар)

Использует два LLM-субагента:
1. Классификация продавца (брокер/владелец) на основе истории объявлений
2. Анализ карточки бизнеса (извлечение финансовых данных)

Зависимости: playwright, playwright-stealth, beautifulsoup4, httpx, rich, lxml

Автор: AI Assistant
"""

import argparse
import csv
import json
import logging
import os
import random
import re
import signal
import sys
import threading
import time
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional
from html import unescape
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout
from playwright_stealth import Stealth

# Глобальный экземпляр stealth
_stealth_instance = Stealth()
from rich.console import Console
from rich.table import Table
from rich.logging import RichHandler
from rich.progress import Progress, SpinnerColumn, BarColumn, TextColumn, TimeRemainingColumn

# ===================== CONFIG =====================
PROXY_API_KEY = "sk-xDCfQfiMv89R6RzI6o144zv6kxrXGT8O"
BASE_URL = "https://api.proxyapi.ru/openai/v1"
MODEL_NAME = "gpt-5-nano-2025-08-07"
SEARCH_URL = "https://www.avito.ru/krasnodar/gotoviy_biznes?cd=1&f=ASgBAgICAUTw3w~C~fUC"
PRICE_MIN = 700_000
BROKERS_LIST = [
    "Мэлс", "Brokerin", "Витрина Бизнеса",
    "Консалтинговое Агенство Готовых Бизнесов",
    "Актив плюс", "Активы для экспертов",
    "Готовый прибыльный бизнес", "Анатолий Солопов"
]
BROKERS_FILE = "brokers.json"
OUTPUT_CSV = "results.csv"
MAX_PAGES = 50  # Лимит страниц пагинации
COOKIES_FILE = "cookies.json"
# Прокси (HTTP/SOCKS5). Оставить None для прямого подключения.
# Примеры: "http://user:pass@proxy.example.com:8080", "socks5://user:pass@proxy.example.com:1080"
PROXY_URL = None
# Опциональный API-ключ для автоматического решения CAPTCHA (2Captcha / AntiCaptcha)
# Оставить None для ручного режима (скрипт поставит паузу и ждёт)
CAPTCHA_API_KEY = None
CAPTCHA_SERVICE = "2captcha"  # "2captcha" или "anticaptcha"
HEADLESS = True  # True — без окна браузера, False — с окном (для ручного прохождения CAPTCHA)
DB_FILE = "avito_data.db"  # SQLite база данных

# Avito Internal API
AVITO_API_KEY = "af0deccbgcgidddjgnvljitntccdduijhdinfgjgfjir"
AVITO_WEB_API = "https://www.avito.ru/web/1/main/items"
AVITO_MOBILE_API = "https://m.avito.ru/api/15/items"
# locationId для Краснодара (определяется из URL поиска)
LOCATION_ID = 621540  # Краснодар (стандартный)
# Альтернатива: 633540 (из cookies buyer_location_id)
CATEGORY_ID = 117  # Готовый бизнес

# Inner API настройки (из avito_scraper01.py — рабочая конфигурация)
INNER_API_ENDPOINT = "https://www.avito.ru/web/1/main/items"
INNER_API_PAGE_LIMIT = 50
INNER_API_RETRY_COUNT = 4  # Кол-во повторов запроса страницы INNER API при 403/429
INNER_API_RETRY_BASE_DELAY_SEC = 2.0  # Базовая пауза для exponential backoff
INNER_API_RETRY_JITTER_SEC = 1.0  # Случайный джиттер к паузе
# ===================== END CONFIG =====================

# ===================== USER-AGENT POOL =====================
# Пул реалистичных User-Agent строк для Chrome/Edge на Windows/Mac 2025-2026
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 OPR/116.0.0.0",
    "Mozilla/5.0 (Windows NT 11.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
]

# Мобильные User-Agent для Mobile API (m.avito.ru)
MOBILE_USER_AGENTS = [
    "Mozilla/5.0 (Linux; Android 13; SM-S908B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (Linux; Android 14; Pixel 8 Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 13; SM-A546B) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/23.0 Chrome/115.0.0.0 Mobile Safari/537.36",
]
# ===================== END USER-AGENT POOL =====================

# ===================== DATABASE =====================

# Глобальный lock для thread-safe записи в БД
_db_lock = threading.Lock()


def init_db(db_path: str = None) -> None:
    """Инициализация SQLite базы данных. Создаёт таблицы если не существуют."""
    path = db_path or DB_FILE
    conn = sqlite3.connect(path)
    cursor = conn.cursor()
    cursor.executescript("""
        CREATE TABLE IF NOT EXISTS listings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE NOT NULL,
            ad_number TEXT DEFAULT '',
            title TEXT DEFAULT '',
            price INTEGER DEFAULT 0,
            seller_name TEXT DEFAULT '',
            seller_url TEXT DEFAULT '',
            date_posted TEXT DEFAULT '',
            views_total INTEGER DEFAULT 0,
            views_today INTEGER DEFAULT 0,
            description TEXT DEFAULT '',
            revenue INTEGER DEFAULT 0,
            expenses INTEGER DEFAULT 0,
            profit INTEGER DEFAULT 0,
            responsibility INTEGER DEFAULT 0,
            is_broker INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_url ON listings(url);
        CREATE INDEX IF NOT EXISTS idx_seller ON listings(seller_name);
        CREATE INDEX IF NOT EXISTS idx_broker ON listings(is_broker);
        CREATE INDEX IF NOT EXISTS idx_title_seller ON listings(title, seller_name);
    """)
    conn.commit()
    conn.close()
    logger.debug(f"БД инициализирована: {path}")


def is_listing_known(url: str, db_path: str = None) -> bool:
    """Проверяет, есть ли объявление с данным URL в базе."""
    path = db_path or DB_FILE
    conn = sqlite3.connect(path)
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM listings WHERE url = ? LIMIT 1", (url,))
    result = cursor.fetchone() is not None
    conn.close()
    return result


def is_listing_known_by_title_seller(title: str, seller_name: str, db_path: str = None) -> bool:
    """Проверяет, есть ли объявление с таким title + seller_name в базе."""
    path = db_path or DB_FILE
    conn = sqlite3.connect(path)
    cursor = conn.cursor()
    cursor.execute(
        "SELECT 1 FROM listings WHERE title = ? AND seller_name = ? LIMIT 1",
        (title, seller_name)
    )
    result = cursor.fetchone() is not None
    conn.close()
    return result


def save_listing(data: dict, db_path: str = None) -> None:
    """Сохраняет или обновляет объявление в базе (upsert по url). Thread-safe."""
    path = db_path or DB_FILE
    with _db_lock:
        conn = sqlite3.connect(path)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO listings (url, ad_number, title, price, seller_name, seller_url,
                                  date_posted, views_total, views_today, description,
                                  revenue, expenses, profit, responsibility, is_broker,
                                  updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(url) DO UPDATE SET
                ad_number = COALESCE(NULLIF(excluded.ad_number, ''), listings.ad_number),
                title = COALESCE(NULLIF(excluded.title, ''), listings.title),
                price = CASE WHEN excluded.price > 0 THEN excluded.price ELSE listings.price END,
                seller_name = COALESCE(NULLIF(excluded.seller_name, ''), listings.seller_name),
                seller_url = COALESCE(NULLIF(excluded.seller_url, ''), listings.seller_url),
                date_posted = COALESCE(NULLIF(excluded.date_posted, ''), listings.date_posted),
                views_total = CASE WHEN excluded.views_total > 0 THEN excluded.views_total ELSE listings.views_total END,
                views_today = excluded.views_today,
                description = COALESCE(NULLIF(excluded.description, ''), listings.description),
                revenue = CASE WHEN excluded.revenue > 0 THEN excluded.revenue ELSE listings.revenue END,
                expenses = CASE WHEN excluded.expenses > 0 THEN excluded.expenses ELSE listings.expenses END,
                profit = CASE WHEN excluded.profit > 0 THEN excluded.profit ELSE listings.profit END,
                responsibility = CASE WHEN excluded.responsibility > 0 THEN excluded.responsibility ELSE listings.responsibility END,
                is_broker = excluded.is_broker,
                updated_at = CURRENT_TIMESTAMP
        """, (
            data.get("url", ""),
            data.get("ad_number", ""),
            data.get("title", ""),
            data.get("price", 0),
            data.get("seller_name", ""),
            data.get("seller_url", ""),
            data.get("date_posted", ""),
            data.get("views_total", 0),
            data.get("views_today", 0),
            data.get("description", ""),
            data.get("revenue", 0),
            data.get("expenses", 0),
            data.get("profit", 0),
            data.get("responsibility", 0),
            data.get("is_broker", 0),
        ))
        conn.commit()
        conn.close()


def is_listing_known_by_title(title: str, db_path: str = None) -> bool:
    """Проверяет наличие объявления в БД по title (без учёта seller)."""
    if not title:
        return False
    path = db_path or DB_FILE
    conn = sqlite3.connect(path)
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM listings WHERE title = ? LIMIT 1", (title,))
    result = cursor.fetchone() is not None
    conn.close()
    return result


def get_known_brokers_from_db(db_path: str = None) -> set:
    """Загружает имена продавцов-брокеров из базы данных."""
    path = db_path or DB_FILE
    conn = sqlite3.connect(path)
    cursor = conn.cursor()
    cursor.execute("SELECT DISTINCT seller_name FROM listings WHERE is_broker = 1 AND seller_name != ''")
    brokers = {row[0].strip().lower() for row in cursor.fetchall()}
    conn.close()
    return brokers


def get_db_stats(db_path: str = None) -> dict:
    """Возвращает статистику по базе данных."""
    path = db_path or DB_FILE
    if not os.path.exists(path):
        return {"total": 0, "brokers": 0, "owners": 0, "no_seller": 0}
    conn = sqlite3.connect(path)
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM listings")
    total = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM listings WHERE is_broker = 1")
    brokers = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM listings WHERE is_broker = 0 AND seller_name != ''")
    owners = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM listings WHERE seller_name = '' OR seller_name IS NULL")
    no_seller = cursor.fetchone()[0]
    conn.close()
    return {"total": total, "brokers": brokers, "owners": owners, "no_seller": no_seller}


def reset_db(db_path: str = None) -> None:
    """Очищает базу данных (удаляет все записи)."""
    path = db_path or DB_FILE
    if os.path.exists(path):
        os.remove(path)
        logger.info(f"БД удалена: {path}")
    init_db(path)
    logger.info("БД пересоздана")

# ===================== END DATABASE =====================

# ===================== JSON DATA EXTRACTION =====================
# Функции для извлечения данных из embedded JSON (window.__initialData__, <script> теги и т.д.)
# Эти методы более надёжны чем CSS-селекторы, так как Avito встраивает структурированные данные в HTML.


def _parse_price_str(price_str: str) -> int:
    """Парсит строку цены в число. Использует основную функцию parse_price."""
    if not price_str:
        return 0
    # Убираем всё кроме цифр
    digits = re.sub(r'[^\d]', '', str(price_str))
    return int(digits) if digits else 0


def _parse_search_json(data: dict) -> list:
    """Извлекает список карточек из embedded JSON страницы поиска."""
    items = []
    
    if not isinstance(data, dict):
        return items
    
    # Рекурсивный поиск массива items/catalog в JSON
    def find_items(obj, depth=0):
        if depth > 10:
            return []
        
        if isinstance(obj, dict):
            # Ищем ключи которые могут содержать список объявлений
            for key in ["items", "catalog", "listings", "results", "data", "list"]:
                if key in obj and isinstance(obj[key], list) and len(obj[key]) > 0:
                    # Проверяем что элементы похожи на объявления
                    first = obj[key][0]
                    if isinstance(first, dict) and any(k in first for k in ["title", "url", "id", "itemId", "price"]):
                        return obj[key]
            # Рекурсивно ищем в значениях
            for value in obj.values():
                found = find_items(value, depth + 1)
                if found:
                    return found
        
        return []
    
    raw_items = find_items(data)
    
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        
        # Извлекаем URL
        url = ""
        for key in ["url", "urlPath", "uri", "link"]:
            if key in item and item[key]:
                url = str(item[key])
                if url.startswith("/"):
                    url = "https://www.avito.ru" + url
                break
        
        # ID
        item_id = str(item.get("id", item.get("itemId", item.get("item_id", ""))))
        
        # Если нет URL но есть ID, строим URL
        if not url and item_id:
            url = f"https://www.avito.ru/{item_id}"
        
        if not url:
            continue
        
        # Title
        title = ""
        for key in ["title", "name", "subject"]:
            if key in item and item[key]:
                title = str(item[key])
                break
        
        # Price
        price = 0
        price_data = item.get("price", item.get("priceDetailed", {}))
        if isinstance(price_data, dict):
            price = _parse_price_str(str(price_data.get("value", price_data.get("amount", 0))))
        else:
            price = _parse_price_str(str(price_data))
        
        # Seller name (может отсутствовать в поиске)
        seller_name = ""
        seller_data = item.get("seller", item.get("user", {}))
        if isinstance(seller_data, dict):
            seller_name = seller_data.get("name", seller_data.get("userName", ""))
        elif isinstance(seller_data, str):
            seller_name = seller_data
        
        items.append({
            "url": url,
            "title": title,
            "price": price,
            "item_id": item_id,
            "seller_name": seller_name,
        })
    
    return items


def _extract_items_from_script(script_text: str) -> list:
    """Пытается извлечь список карточек из текста <script> тега."""
    items = []
    
    # Ищем JSON-подобные структуры
    # Паттерн 1: прямой JSON
    json_patterns = [
        r'window\.__initialData__\s*=\s*({.+?});?\s*(?:</script>|$)',
        r'window\.__remixContext\s*=\s*({.+?});?\s*(?:</script>|$)',
        r'window\.__PRELOADED_STATE__\s*=\s*({.+?});?\s*(?:</script>|$)',
        r'"items"\s*:\s*(\[.+?\])\s*[,}]',
    ]
    
    for pattern in json_patterns:
        match = re.search(pattern, script_text, re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(1))
                if isinstance(data, list):
                    return _parse_search_json({"items": data})
                elif isinstance(data, dict):
                    return _parse_search_json(data)
            except (json.JSONDecodeError, ValueError):
                continue
    
    return items


def _find_seller_in_json(data, depth=0) -> dict:
    """Рекурсивно ищет информацию о продавце в JSON-данных."""
    if depth > 15:
        return {}
    
    if isinstance(data, dict):
        # Прямое совпадение ключей
        for key in ["seller", "sellerInfo", "seller_info", "user", "userInfo"]:
            if key in data and isinstance(data[key], dict):
                seller = data[key]
                name = seller.get("name", seller.get("userName", seller.get("publicName", "")))
                if name:
                    url = seller.get("url", seller.get("profileUrl", seller.get("publicProfileLink", "")))
                    if url and url.startswith("/"):
                        url = "https://www.avito.ru" + url
                    return {"name": name, "url": url}
        
        # Ключи со строковым значением
        for key in ["sellerName", "seller_name", "userName"]:
            if key in data and isinstance(data[key], str) and data[key]:
                return {"name": data[key], "url": ""}
        
        # Рекурсия по значениям
        for value in data.values():
            found = _find_seller_in_json(value, depth + 1)
            if found:
                return found
    
    elif isinstance(data, list):
        for item in data[:5]:  # Ограничиваем глубину
            found = _find_seller_in_json(item, depth + 1)
            if found:
                return found
    
    return {}


def extract_search_data(page) -> list:
    """
    Извлекает данные карточек из embedded JSON на странице поиска Avito.
    
    Стратегия (по приоритету):
    1. window.__initialData__ — основной источник (Avito SSR data)
    2. Парсинг <script> тегов с JSON-подобным содержимым
    3. Перехват данных из data-атрибутов элементов
    
    Returns:
        Список словарей: [{url, title, price, item_id, seller_name}, ...]
    """
    items = []
    
    # === Стратегия 1: window.__initialData__ ===
    try:
        data = page.evaluate("""() => {
            // Пробуем разные глобальные переменные которые Avito использует
            const sources = [
                window.__initialData__,
                window.__remixContext,
                window.__PRELOADED_STATE__,
                window.__NEXT_DATA__,
                window.__APP_STATE__,
                window.__data,
            ];
            for (const src of sources) {
                if (src && typeof src === 'object') return src;
            }
            return null;
        }""")
        if data:
            logger.debug(f"Найден embedded JSON (ключи: {list(data.keys())[:10] if isinstance(data, dict) else type(data).__name__})")
            items = _parse_search_json(data)
            if items:
                logger.info(f"Извлечено {len(items)} карточек из embedded JSON")
                return items
    except Exception as e:
        logger.debug(f"window.__initialData__ не найден: {e}")
    
    # === Стратегия 2: Поиск JSON в <script> тегах ===
    try:
        scripts_data = page.evaluate("""() => {
            const scripts = document.querySelectorAll('script:not([src])');
            const results = [];
            for (const script of scripts) {
                const text = script.textContent || '';
                // Ищем script теги с большим JSON (>1000 символов — вероятно данные)
                if (text.length > 1000 && (text.includes('"items"') || text.includes('"catalog"') || text.includes('"listings"'))) {
                    results.push(text.substring(0, 50000));  // Ограничиваем размер
                }
            }
            return results;
        }""")
        for script_text in (scripts_data or []):
            parsed_items = _extract_items_from_script(script_text)
            if parsed_items:
                logger.info(f"Извлечено {len(parsed_items)} карточек из <script> тегов")
                items.extend(parsed_items)
                return items
    except Exception as e:
        logger.debug(f"Парсинг <script> тегов: {e}")
    
    # === Стратегия 3: data-атрибуты элементов ===
    try:
        elements_data = page.evaluate("""() => {
            const cards = document.querySelectorAll('[data-marker="item"]');
            const items = [];
            for (const card of cards) {
                const itemId = card.getAttribute('data-item-id') || card.getAttribute('id') || '';
                const link = card.querySelector('a[itemprop="url"], a[data-marker="item-title"], h3 a');
                const priceEl = card.querySelector('meta[itemprop="price"], [data-marker="item-price"]');
                const titleEl = card.querySelector('[data-marker="item-title"], h3');
                
                if (link) {
                    const href = link.getAttribute('href') || '';
                    const url = href.startsWith('/') ? 'https://www.avito.ru' + href : href;
                    items.push({
                        url: url,
                        title: titleEl ? titleEl.innerText.trim() : '',
                        price: priceEl ? (priceEl.getAttribute('content') || priceEl.innerText || '0') : '0',
                        item_id: itemId,
                        seller_name: ''  // На странице поиска обычно нет имени продавца
                    });
                }
            }
            return items;
        }""")
        if elements_data:
            for item in elements_data:
                item["price"] = _parse_price_str(str(item.get("price", "0")))
            items = elements_data
            logger.info(f"Извлечено {len(items)} карточек из data-атрибутов")
    except Exception as e:
        logger.debug(f"Парсинг data-атрибутов: {e}")
    
    return items


def extract_item_data(page, item_url: str) -> dict:
    """
    Извлекает все данные объявления из embedded JSON на странице карточки.
    
    Стратегия:
    1. window.__initialData__ — основной источник (содержит seller info)
    2. Парсинг <script> тегов
    3. CSS-селекторы (fallback)
    
    Returns:
        Словарь с данными: {title, price, seller_name, seller_url, date_posted,
                            views_total, views_today, description, ad_number, url}
    """
    result = {
        "url": item_url,
        "title": "",
        "price": 0,
        "ad_number": "",
        "date_posted": "",
        "views_total": 0,
        "views_today": 0,
        "seller_name": "",
        "seller_url": "",
        "description": "",
    }
    
    # === Стратегия 1: Извлечение из JS объектов ===
    try:
        data = page.evaluate("""() => {
            // Собираем всё что можно из разных источников
            const result = {};
            
            // Пробуем глобальные переменные
            const sources = [
                window.__initialData__,
                window.__remixContext,
                window.__PRELOADED_STATE__,
                window.__NEXT_DATA__,
                window.__APP_STATE__,
                window.__data,
            ];
            for (const src of sources) {
                if (src && typeof src === 'object') {
                    result.globalData = src;
                    break;
                }
            }
            
            // Собираем seller info из DOM (data-атрибуты)
            const sellerEl = document.querySelector('[data-marker="seller-info/name"]') 
                          || document.querySelector('[data-marker="seller-link/link"]')
                          || document.querySelector('a[data-marker*="seller"]');
            if (sellerEl) {
                result.seller_name = sellerEl.innerText.trim();
                result.seller_url = sellerEl.getAttribute('href') || '';
            }
            
            // Title
            const titleEl = document.querySelector('h1[data-marker="item-view/title-info"]')
                         || document.querySelector('h1[itemprop="name"]')
                         || document.querySelector('h1');
            if (titleEl) result.title = titleEl.innerText.trim();
            
            // Price
            const priceEl = document.querySelector('span[data-marker="item-view/item-price"]')
                         || document.querySelector('[itemprop="price"]');
            if (priceEl) result.price = priceEl.getAttribute('content') || priceEl.innerText || '';
            
            // Description
            const descEl = document.querySelector('[data-marker="item-view/item-description"]')
                        || document.querySelector('[itemprop="description"]');
            if (descEl) result.description = descEl.innerText.trim().substring(0, 5000);
            
            // Date
            const dateEl = document.querySelector('span[data-marker="item-view/item-date"]');
            if (dateEl) result.date = dateEl.innerText.trim();
            
            // Ad number
            const bodyText = document.body ? document.body.innerText : '';
            const adMatch = bodyText.match(/№\\s*(\\d+)/);
            if (adMatch) result.ad_number = adMatch[1];
            
            // Views
            const viewsMatch = bodyText.match(/(\\d[\\d\\s]*)\\s*просмотр/);
            if (viewsMatch) result.views_total = viewsMatch[1].replace(/\\s/g, '');
            
            const todayMatch = bodyText.match(/\\+\\s*(\\d+)\\s*сегодня/);
            if (todayMatch) result.views_today = todayMatch[1];
            
            return result;
        }""")
        
        if data:
            # Обработка прямых DOM-данных
            if data.get("seller_name"):
                result["seller_name"] = data["seller_name"]
            if data.get("seller_url"):
                url = data["seller_url"]
                if url.startswith("/"):
                    url = "https://www.avito.ru" + url
                result["seller_url"] = url
            if data.get("title"):
                result["title"] = data["title"]
            if data.get("price"):
                result["price"] = _parse_price_str(str(data["price"]))
            if data.get("description"):
                result["description"] = data["description"]
            if data.get("date"):
                result["date_posted"] = data["date"]
            if data.get("ad_number"):
                result["ad_number"] = data["ad_number"]
            if data.get("views_total"):
                try:
                    result["views_total"] = int(str(data["views_total"]).replace(" ", ""))
                except (ValueError, TypeError):
                    pass
            if data.get("views_today"):
                try:
                    result["views_today"] = int(data["views_today"])
                except (ValueError, TypeError):
                    pass
            
            # Попытка извлечь seller из глобальных данных
            global_data = data.get("globalData")
            if global_data and not result["seller_name"]:
                seller = _find_seller_in_json(global_data)
                if seller:
                    result["seller_name"] = seller.get("name", "")
                    if not result["seller_url"] and seller.get("url"):
                        result["seller_url"] = seller["url"]
            
            logger.debug(f"extract_item_data: title='{result['title'][:30] if result['title'] else ''}', "
                        f"seller='{result['seller_name']}', price={result['price']}")
    
    except Exception as e:
        logger.warning(f"Ошибка извлечения данных из страницы: {e}")
    
    # === Стратегия 2: Поиск seller в <script> тегах ===
    if not result["seller_name"]:
        try:
            seller_data = page.evaluate("""() => {
                const scripts = document.querySelectorAll('script:not([src])');
                for (const script of scripts) {
                    const text = script.textContent || '';
                    // Ищем паттерны с seller/продавец данными
                    if (text.includes('seller') || text.includes('Seller') || text.includes('userName')) {
                        // Пробуем найти JSON с seller info
                        const patterns = [
                            /"seller"\\s*:\\s*\\{[^}]*"name"\\s*:\\s*"([^"]+)"/,
                            /"sellerName"\\s*:\\s*"([^"]+)"/,
                            /"userName"\\s*:\\s*"([^"]+)"/,
                            /"seller_name"\\s*:\\s*"([^"]+)"/,
                            /"publicProfileLink"\\s*:\\s*"([^"]+)"/,
                        ];
                        for (const pattern of patterns) {
                            const match = text.match(pattern);
                            if (match) return {name: match[1], script_length: text.length};
                        }
                    }
                }
                return null;
            }""")
            if seller_data and seller_data.get("name"):
                result["seller_name"] = seller_data["name"]
                logger.debug(f"Seller найден в <script>: {result['seller_name']}")
        except Exception as e:
            logger.debug(f"Поиск seller в <script>: {e}")
    
    # === Стратегия 3: Fallback CSS-парсинг (старый метод) ===
    if not result["seller_name"]:
        try:
            html = page.content()
            soup = BeautifulSoup(html, "lxml")
            seller_elem = select_first(soup, "seller_name")
            if seller_elem:
                result["seller_name"] = seller_elem.get_text(strip=True)
                href = seller_elem.get("href")
                if href:
                    result["seller_url"] = f"https://www.avito.ru{href}" if href.startswith("/") else href
            if not result["seller_name"]:
                seller_block = select_first(soup, "seller_block")
                if seller_block:
                    link = seller_block.select_one("a")
                    if link:
                        result["seller_name"] = link.get_text(strip=True)
                        href = link.get("href")
                        if href and not result["seller_url"]:
                            result["seller_url"] = f"https://www.avito.ru{href}" if href.startswith("/") else href
        except Exception as e:
            logger.debug(f"CSS fallback для seller: {e}")
    
    return result

# ===================== END JSON DATA EXTRACTION =====================


def fetch_item_details_api(item_id: str, cookies_dict: dict = None, item_url: str = None) -> dict:
    """
    Получает полные данные объявления через загрузку HTML страницы карточки.
    Извлекает seller_name из встроенного JSON и DOM-элементов.
    
    Args:
        item_id: ID объявления
        cookies_dict: Словарь cookies для авторизации
        item_url: Полный URL карточки (если есть)
    
    Returns:
        Словарь с данными карточки
    """
    result = {
        "item_id": item_id,
        "title": "",
        "price": 0,
        "seller_name": "",
        "seller_url": "",
        "description": "",
        "date_posted": "",
        "views_total": 0,
        "views_today": 0,
        "ad_number": item_id,
        "url": item_url or f"https://www.avito.ru/{item_id}",
    }
    
    # Формируем URL карточки
    page_url = item_url
    if not page_url:
        # Если URL не передан, пробуем сформировать по item_id
        # Но это может не работать без полного slug
        page_url = f"https://www.avito.ru/{item_id}"
    
    # Убираем query-параметры из URL (чтобы избежать редиректов)
    if "?" in page_url:
        page_url = page_url.split("?")[0]
    
    logger.debug(f"[fetch_item_details_api] Загрузка HTML: {page_url}")
    
    # Desktop headers
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept-Encoding": "gzip, deflate, br",
        "Referer": "https://www.avito.ru/",
        "DNT": "1",
        "Connection": "keep-alive",
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-User": "?1",
    }
    
    # Cookies для авторизации
    api_cookies = None
    if cookies_dict:
        api_cookies = {k: v for k, v in cookies_dict.items()
                       if k in ("sessid", "session", "u", "f", "ft", "__cf_bm", "cf_clearance", "srv_id", "buyer_location_id", "buyer_local_priority")}
        if not api_cookies:
            api_cookies = None
    
    try:
        rate_limiter.wait()
        
        with httpx.Client(timeout=30.0, follow_redirects=True, http2=False) as client:
            response = client.get(page_url, headers=headers, cookies=api_cookies)
        
        logger.debug(f"[fetch_item_details_api] HTTP {response.status_code} для {page_url[:60]}")
        
        if response.status_code == 200:
            rate_limiter.on_success()
            html = response.text
            soup = BeautifulSoup(html, "lxml")
            
            # === ИЗВЛЕЧЕНИЕ ИЗ <script> ТЕГОВ ===
            json_data = None
            for script in soup.select('script[type="application/json"], script[data-mfe-state], script'):
                script_text = script.get_text(" ", strip=True) or ""
                if len(script_text) < 200:
                    continue
                
                # Пробуем распарсить JSON
                if script_text.startswith(('{', '[')):
                    try:
                        parsed = json.loads(unescape(script_text))
                        
                        # Ищем seller в JSON
                        if not result["seller_name"]:
                            seller = extract_seller_from_inner_api_item(parsed)
                            if seller:
                                result["seller_name"] = seller
                                logger.debug(f"[fetch_item_details_api] seller из JSON: '{seller}'")
                        
                        # Ищем другие поля
                        if not json_data and isinstance(parsed, dict):
                            json_data = parsed
                    except (json.JSONDecodeError, ValueError):
                        # Пробуем regex-поиск
                        if not result["seller_name"]:
                            found = extract_seller_from_json_like_text(script_text)
                            if found:
                                result["seller_name"] = found
                                logger.debug(f"[fetch_item_details_api] seller из regex: '{found}'")
                else:
                    # Не-JSON скрипт — пробуем regex
                    if not result["seller_name"] and "seller" in script_text.lower():
                        found = extract_seller_from_json_like_text(script_text)
                        if found:
                            result["seller_name"] = found
                            logger.debug(f"[fetch_item_details_api] seller из script regex: '{found}'")
            
            # === ИЗВЛЕЧЕНИЕ ИЗ DOM ===
            
            # Title
            if not result["title"]:
                title_elem = select_first(soup, "business_title")
                if title_elem:
                    result["title"] = title_elem.get_text(" ", strip=True)
                    logger.debug(f"[fetch_item_details_api] title из DOM: '{result['title'][:40]}'")
            
            # Price
            if not result["price"] or result["price"] == 0:
                price_elem = select_first(soup, "business_price")
                if price_elem:
                    price_text = price_elem.get_text(" ", strip=True)
                    result["price"] = parse_price(price_text)
                    logger.debug(f"[fetch_item_details_api] price из DOM: {result['price']}")
                # Также проверим meta[itemprop=price]
                if not result["price"]:
                    meta_price = soup.select_one('meta[itemprop="price"]')
                    if meta_price:
                        result["price"] = parse_price(meta_price.get("content", ""))
            
            # Description
            if not result["description"]:
                desc_elem = select_first(soup, "business_description")
                if desc_elem:
                    result["description"] = desc_elem.get_text(" ", strip=True)[:5000]
                    logger.debug(f"[fetch_item_details_api] description: {len(result['description'])} chars")
            
            # Date
            if not result["date_posted"]:
                date_elem = select_first(soup, "business_date")
                if date_elem:
                    result["date_posted"] = date_elem.get_text(" ", strip=True)
                    logger.debug(f"[fetch_item_details_api] date: '{result['date_posted']}'")
            
            # Seller из DOM (если ещё не нашли)
            if not result["seller_name"]:
                seller_elem = select_first(soup, "seller_name")
                if seller_elem:
                    result["seller_name"] = normalize_seller_preview_name(seller_elem.get_text(" ", strip=True))
                    logger.debug(f"[fetch_item_details_api] seller из DOM: '{result['seller_name']}'")
            
            # Seller из блока
            if not result["seller_name"]:
                seller_block = select_first(soup, "seller_block")
                if seller_block:
                    for a in seller_block.select("a[href]"):
                        candidate = normalize_seller_preview_name(a.get_text(" ", strip=True))
                        if candidate:
                            result["seller_name"] = candidate
                            logger.debug(f"[fetch_item_details_api] seller из блока: '{candidate}'")
                            break
            
            # Seller из ссылок /user/, /profile/, /brands/
            if not result["seller_name"]:
                for a in soup.select('a[href*="/user/"], a[href*="/profile/"], a[href*="/brands/"]'):
                    candidate = normalize_seller_preview_name(a.get_text(" ", strip=True))
                    if candidate:
                        result["seller_name"] = candidate
                        # Также сохраним seller_url
                        href = a.get("href", "")
                        if href:
                            if href.startswith("/"):
                                result["seller_url"] = f"https://www.avito.ru{href}"
                            elif href.startswith("http"):
                                result["seller_url"] = href
                        logger.debug(f"[fetch_item_details_api] seller из ссылки: '{candidate}'")
                        break
            
            # Views — ищем паттерн "просмотр" в тексте
            page_text = soup.get_text(" ", strip=True)
            views_match = re.search(r'(\d[\d\s]*)\s*просмотр', page_text, re.IGNORECASE)
            if views_match:
                views_str = re.sub(r'\s+', '', views_match.group(1))
                if views_str.isdigit():
                    result["views_total"] = int(views_str)
                    logger.debug(f"[fetch_item_details_api] views: {result['views_total']}")
            
            # Ad number — ищем "№ объявления"
            ad_match = re.search(r'№\s*объявления[:\s]*(\d+)', page_text, re.IGNORECASE)
            if ad_match:
                result["ad_number"] = ad_match.group(1)
                logger.debug(f"[fetch_item_details_api] ad_number: {result['ad_number']}")
            
            # Финальный fallback для seller через выделенную функцию
            if not result["seller_name"]:
                result["seller_name"] = extract_seller_from_item_page_html(html)
                if result["seller_name"]:
                    logger.debug(f"[fetch_item_details_api] seller из fallback: '{result['seller_name']}'")
            
            logger.info(f"HTML OK: '{result['title'][:35]}' seller='{result['seller_name']}' price={result['price']}")
            return result
        
        elif response.status_code == 404:
            logger.warning(f"[fetch_item_details_api] 404 для {page_url[:60]}")
            return result
        
        elif response.status_code in (403, 429):
            rate_limiter.on_block()
            logger.warning(f"[fetch_item_details_api] {response.status_code} для {page_url[:60]}")
            return result
        
        else:
            logger.debug(f"[fetch_item_details_api] HTTP {response.status_code} для {page_url[:60]}")
            return result
            
    except Exception as e:
        logger.error(f"[fetch_item_details_api] Ошибка для {page_url[:60]}: {e}")
        return result


# ===================== SELECTORS =====================
# Версионированные CSS-селекторы для парсинга Avito.
# При изменении вёрстки — обновить только здесь.
SELECTORS = {
    # Страница поиска — карточки
    "search_cards": [
        '[data-marker="item"]',
        'div[itemtype="http://schema.org/Product"]',
        '.iva-item-root',
    ],
    # Карточка на странице поиска — заголовок
    "card_title": [
        '[data-marker="item-title"]',
        'h3[itemprop="name"]',
        'h3 a',
        'h3',
    ],
    # Карточка на странице поиска — URL
    "card_url": [
        'a[itemprop="url"]',
        'a[data-marker="item-title"]',
        'h3 a',
    ],
    # Карточка на странице поиска — цена (meta)
    "card_price_meta": [
        'meta[itemprop="price"]',
    ],
    # Карточка на странице поиска — цена (элемент)
    "card_price": [
        '[data-marker="item-price"]',
        '[itemprop="price"]',
        'span[data-marker="item-price"]',
    ],
    # Пагинация — следующая страница
    "pagination_next": [
        '[data-marker="pagination-button/nextPage"]',
        'a[class*="pagination-page"][rel="next"]',
        'a.pagination-page_next',
    ],
    # Страница карточки бизнеса — заголовок
    "business_title": [
        'h1[data-marker="item-view/title-info"]',
        'h1[itemprop="name"]',
        'span[data-marker="item-view/title-info"]',
        'h1',
    ],
    # Страница карточки — цена
    "business_price": [
        'span[data-marker="item-view/item-price"]',
        'span[itemprop="price"]',
        '[data-marker="item-view/item-price"]',
        '[itemprop="price"]',
        'span[class*="price-value"]',
    ],
    # Страница карточки — дата
    "business_date": [
        'span[data-marker="item-view/item-date"]',
        'span[data-marker="item-date"]',
        'span[class*="date-info"]',
    ],
    # Страница карточки — описание
    "business_description": [
        '[data-marker="item-view/item-description"]',
        '[itemprop="description"]',
        'div[class*="item-description"]',
        '.item-description',
    ],
    # Страница карточки — параметры
    "business_params": [
        '[data-marker="item-view/item-params"]',
        '[class*="params-paramsList"]',
    ],
    # Страница карточки — имя продавца
    "seller_name": [
        '[data-marker="seller-info/name"]',
        '[data-marker="seller-link/link"]',
        'a[class*="seller-info-name"]',
        'div[data-marker="seller-info/name"] a',
        '.seller-info-name a',
    ],
    # Страница карточки — блок продавца (fallback)
    "seller_block": [
        '[class*="seller-info"]',
        '[data-marker="seller-info"]',
    ],
    # Профиль продавца — объявления
    "profile_listings": [
        '[data-marker="item"]',
        '.profile-item',
        '.iva-item-root',
    ],
    # Профиль — заголовок элемента
    "profile_item_title": [
        '[data-marker="item-title"]',
        'a[itemprop="url"]',
        'h3',
    ],
}
# ===================== END SELECTORS =====================


# ===================== INNER API HELPER FUNCTIONS =====================
# Функции для работы с внутренним API Avito (перенесены из avito_scraper01.py)


def normalize_seller_preview_name(raw_name: str) -> str:
    """
    Нормализует имя автора из карточки выдачи.
    Возвращает пустую строку, если это похоже не на имя продавца.
    """
    if not raw_name:
        return ""

    cleaned = unescape(raw_name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" \n\r\t|•·")
    cleaned = re.sub(r"\s*[|•·]\s*", " ", cleaned)
    cleaned = re.sub(r"\d+\s+заверш[ёе]н\w*\s+объявлен\w*", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"\d+\s+объявлен\w*", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned_lower = cleaned.lower()

    # Отсекаем типичные не-имена
    noise_markers = (
        "сегодня", "вчера", "назад", "просмотр", "контакт",
        "доставка", "в наличии", "подпис", "показать телефон",
        "профиль подтвержден", "рейтинг", "онлайн",
    )
    if any(marker in cleaned_lower for marker in noise_markers):
        return ""

    # Слишком длинные/короткие строки вероятнее не имя автора
    if len(cleaned) < 2 or len(cleaned) > 120:
        return ""

    return cleaned


def normalize_broker_key(name: str) -> str:
    """Нормализует имя продавца/брокера для устойчивого сравнения."""
    if not name:
        return ""
    normalized = normalize_seller_preview_name(name) or (name or "")
    normalized = unescape(normalized).strip().lower()
    normalized = re.sub(r"[^a-zа-я0-9\s]+", " ", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def is_known_broker_name(seller_name: str, brokers_set: set) -> bool:
    """Проверяет, относится ли продавец к известным брокерам (устойчиво к шуму и вариациям)."""
    seller_key = normalize_broker_key(seller_name)
    if not seller_key:
        return False
    if seller_key in brokers_set:
        return True
    for broker in brokers_set:
        if broker and (seller_key.startswith(f"{broker} ") or f" {broker} " in f" {seller_key} "):
            return True
    return False


def extract_first_nonempty(source: dict, keys: list, default=None):
    """Возвращает первое непустое значение по списку ключей (с поддержкой dot-path)."""
    for key in keys:
        cursor = source
        try:
            for part in key.split("."):
                if isinstance(cursor, dict):
                    cursor = cursor.get(part)
                else:
                    cursor = None
                    break
            if cursor not in (None, "", []):
                return cursor
        except Exception:
            continue
    return default


def collect_key_values(node, predicate, out: list, path: str = "") -> None:
    """Рекурсивно собирает значения из JSON, ключи которых удовлетворяют predicate(key, path)."""
    if isinstance(node, dict):
        for key, value in node.items():
            key_str = str(key)
            next_path = f"{path}.{key_str}" if path else key_str
            if predicate(key_str, next_path):
                out.append(value)
            collect_key_values(value, predicate, out, next_path)
    elif isinstance(node, list):
        for idx, value in enumerate(node):
            next_path = f"{path}[{idx}]"
            collect_key_values(value, predicate, out, next_path)


def extract_title_from_inner_api_item(item: dict, item_url: str = "") -> str:
    """Робастно извлекает title из JSON карточки внутреннего API."""
    direct_title = extract_first_nonempty(
        item,
        [
            "title",
            "item.title",
            "snippet.title",
            "itemSnippet.title",
            "iva.title",
            "heading",
            "name",
        ],
        "",
    )
    if direct_title and len(str(direct_title).strip()) >= 3:
        return str(direct_title).strip()

    title_candidates = []
    skip_context = {"seller", "user", "owner", "shop", "location", "geo", "address", "price", "rating"}
    wanted_keys = {"title", "name", "itemtitle", "itemname", "headline", "heading"}

    def title_predicate(key: str, path: str) -> bool:
        key_norm = re.sub(r"[^a-z]+", "", key.lower())
        if key_norm not in wanted_keys:
            return False
        path_l = path.lower()
        return not any(ctx in path_l for ctx in skip_context)

    collect_key_values(item, title_predicate, title_candidates)
    for candidate in title_candidates:
        if isinstance(candidate, str):
            text = re.sub(r"\s+", " ", candidate).strip()
            if 5 <= len(text) <= 200:
                return text

    if item_url:
        slug = item_url.rstrip("/").split("/")[-1]
        slug = re.sub(r"-\d+$", "", slug).replace("-", " ").strip()
        if slug:
            return slug
    return ""


def extract_price_from_inner_api_item(item: dict) -> int:
    """Робастно извлекает цену из JSON карточки внутреннего API."""
    direct_price = extract_first_nonempty(
        item,
        [
            "priceDetailed.value",
            "price.value",
            "priceDetailed.price",
            "price.price",
            "price",
            "item.price",
            "iva.price",
            "snippet.price",
        ],
        0,
    )
    if not isinstance(direct_price, (dict, list)):
        parsed = parse_price(str(direct_price))
        if parsed > 0:
            return parsed

    price_candidates = []

    def price_predicate(key: str, path: str) -> bool:
        key_l = key.lower()
        path_l = path.lower()
        return "price" in key_l or "price" in path_l or "стоим" in key_l

    collect_key_values(item, price_predicate, price_candidates)
    parsed_values = []
    for value in price_candidates:
        if isinstance(value, (int, float)):
            parsed_values.append(int(value))
        elif isinstance(value, str):
            price = parse_price(value)
            if price > 0:
                parsed_values.append(price)
        elif isinstance(value, dict):
            for k in ("value", "price", "amount", "rub"):
                if k in value:
                    price = parse_price(str(value[k]))
                    if price > 0:
                        parsed_values.append(price)
    return max(parsed_values) if parsed_values else 0


def extract_seller_from_inner_api_item(item: dict) -> str:
    """
    Пытается извлечь продавца из JSON карточки внутреннего API.
    Сначала точечные пути, затем рекурсивный обход словарей с seller/user/owner контекстом.
    """
    # 17 ключей для извлечения имени продавца
    direct_keys = [
        "seller.name",
        "seller.title",
        "seller.displayName",
        "seller.userName",
        "seller.profileName",
        "sellerInfo.name",
        "sellerInfo.title",
        "user.name",
        "user.title",
        "owner.name",
        "owner.title",
        "shop.name",
        "shop.title",
        "author.name",
        "author.title",
        "contacts.name",
        "dto.seller.name",
        "iva.seller.name",
        "iva.user.name",
    ]
    direct_candidate = extract_first_nonempty(item, direct_keys, "")
    normalized = normalize_seller_preview_name(str(direct_candidate or ""))
    if normalized:
        return normalized

    context_keys = {
        "seller", "sellerinfo", "user", "owner", "shop", "author", "contact",
        "profile", "agency", "company", "account", "manager", "business",
    }
    value_keys = {
        "name", "title", "displayname", "username", "profilename", "fullname",
        "accountname", "publicname",
    }

    def walk(node, parent_key: str = "") -> str:
        if isinstance(node, dict):
            for key, value in node.items():
                key_norm = re.sub(r"[^a-z]+", "", str(key).lower())
                if key_norm in value_keys and isinstance(value, str):
                    if parent_key in context_keys or "seller" in parent_key or "user" in parent_key:
                        val = normalize_seller_preview_name(value)
                        if val:
                            return val
                if key_norm in value_keys and isinstance(value, dict):
                    for inner_key in ("text", "value", "title", "name"):
                        inner_val = value.get(inner_key)
                        if isinstance(inner_val, str):
                            val = normalize_seller_preview_name(inner_val)
                            if val:
                                return val
                result = walk(value, key_norm)
                if result:
                    return result
        elif isinstance(node, list):
            for child in node:
                result = walk(child, parent_key)
                if result:
                    return result
        return ""

    return walk(item, "")


def extract_seller_from_data_blob(data_obj) -> str:
    """
    Рекурсивно ищет имя продавца в JSON/словарях.
    Используется для поиска seller в встроенных JSON страницы карточки.
    """
    target_keys = {
        "sellername", "seller_name", "username", "user_name", "name",
        "displayname", "display_name", "shopname", "shop_name", "ownername",
        "authorname", "author_name",
    }
    if isinstance(data_obj, dict):
        for key, value in data_obj.items():
            key_norm = re.sub(r"[^a-z_]+", "", str(key).lower())
            if key_norm in target_keys and isinstance(value, str):
                normalized = normalize_seller_preview_name(value)
                if normalized:
                    return normalized
            found = extract_seller_from_data_blob(value)
            if found:
                return found
    elif isinstance(data_obj, list):
        for item in data_obj:
            found = extract_seller_from_data_blob(item)
            if found:
                return found
    return ""


def extract_seller_from_json_like_text(text: str) -> str:
    """Пытается извлечь имя продавца из JSON-подобного текста."""
    if not text or len(text) < 8:
        return ""
    candidate_text = unescape(text)
    candidate_text = candidate_text.strip()
    if "{" in candidate_text and "}" in candidate_text:
        try:
            parsed = json.loads(candidate_text)
            found = extract_seller_from_data_blob(parsed)
            if found:
                return found
        except Exception:
            pass
    # Regex fallback по типичным ключам
    regexes = [
        r'"sellerName"\s*:\s*"([^"]+)"',
        r'"seller_name"\s*:\s*"([^"]+)"',
        r'"userName"\s*:\s*"([^"]+)"',
        r'"displayName"\s*:\s*"([^"]+)"',
        r'"shopName"\s*:\s*"([^"]+)"',
        r'"authorName"\s*:\s*"([^"]+)"',
        r'"name"\s*:\s*"([^"]{2,120})"',
    ]
    for pattern in regexes:
        match = re.search(pattern, candidate_text, flags=re.IGNORECASE)
        if match:
            normalized = normalize_seller_preview_name(match.group(1))
            if normalized:
                return normalized
    return ""


def extract_seller_from_item_page_html(html: str) -> str:
    """
    Извлекает имя продавца со страницы объявления (HTML).
    Используется когда API не возвращает seller_name.
    """
    if not html:
        return ""

    soup = BeautifulSoup(html, "lxml")

    # 1) Прямые селекторы для seller
    seller_elem = select_first(soup, "seller_name")
    if seller_elem:
        candidate = normalize_seller_preview_name(seller_elem.get_text(" ", strip=True))
        if candidate:
            return candidate

    # 2) Блок продавца
    seller_block = select_first(soup, "seller_block")
    if seller_block:
        for a in seller_block.select("a[href]"):
            candidate = normalize_seller_preview_name(a.get_text(" ", strip=True))
            if candidate:
                return candidate

    # 3) Ссылки на профиль пользователя
    for a in soup.select('a[href*="/user/"], a[href*="/profile/"], a[href*="/brands/"]'):
        candidate = normalize_seller_preview_name(a.get_text(" ", strip=True))
        if candidate:
            return candidate

    # 4) Поиск в <script> тегах с JSON
    for script in soup.select("script"):
        script_text = script.get_text(" ", strip=True)
        if not script_text or len(script_text) < 50:
            continue
        found = extract_seller_from_json_like_text(script_text)
        if found:
            return found

    return ""


def normalize_inner_api_item(item: dict) -> dict:
    """Нормализует карточку из JSON внутреннего API к общему формату листинга."""
    item_id = extract_first_nonempty(item, ["id", "itemId", "item.id"], "")
    url = extract_first_nonempty(
        item,
        ["urlPath", "url", "item.urlPath", "item.url", "actionUrl", "targetUrl"],
        "",
    )
    if url and url.startswith("/"):
        url = f"https://www.avito.ru{url}"
    title = extract_title_from_inner_api_item(item, item_url=url) or "Без названия"
    price = extract_price_from_inner_api_item(item)
    seller_name = extract_seller_from_inner_api_item(item)
    return {
        "id": str(item_id or ""),
        "title": str(title),
        "price": price,
        "url": str(url or ""),
        "seller_name": seller_name,
        "raw": item,
    }


def build_inner_api_params(search_url: str, offset: int) -> dict:
    """Собирает параметры запроса к /web/1/main/items на основе URL поиска и пагинации."""
    parsed = urlparse(search_url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    params = {
        "forceLocation": "false",
        "limit": INNER_API_PAGE_LIMIT,
        "offset": offset,
    }

    # Берём только полезные ключи из URL поиска (ВАЖНО: f, cd, q и другие фильтры)
    passthrough_keys = {
        "locationId", "categoryId", "query", "q", "sort", "f", "priceMin", "priceMax",
        "radius", "owner", "s", "cd",
    }
    for key, values in query.items():
        if key in passthrough_keys and values:
            params[key] = values[-1]

    # Ключ `p` для API не нужен (у нас offset)
    params.pop("p", None)
    return params


def build_inner_api_headers(cookies_dict: dict, referer_url: str) -> dict:
    """Формирует заголовки для запроса к внутреннему API Avito."""
    cookie_header = "; ".join(f"{k}={v}" for k, v in (cookies_dict or {}).items() if k and v)
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
        "Referer": referer_url or "https://www.avito.ru/",
        "X-Requested-With": "XMLHttpRequest",
    }
    if cookie_header:
        headers["Cookie"] = cookie_header
    return headers


def canonicalize_avito_url(url: str) -> str:
    """Нормализует URL объявления (scheme+host+path, без query/fragment)."""
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        if not parsed.netloc:
            return ""
        path = (parsed.path or "").rstrip("/")
        return f"{parsed.scheme}://{parsed.netloc}{path}"
    except Exception:
        return ""


# ===================== END INNER API HELPER FUNCTIONS =====================


def select_first(element, selector_key: str, attr: str = None):
    """
    Пробует CSS-селекторы из SELECTORS[selector_key] по порядку.
    Возвращает первый найденный элемент (или значение атрибута если attr задан).
    Логирует на debug-уровне какой селектор сработал.
    """
    selectors = SELECTORS.get(selector_key, [])
    for selector in selectors:
        try:
            result = element.select_one(selector)
            if result:
                logger.debug(f"Селектор '{selector}' сработал для '{selector_key}'")
                if attr:
                    return result.get(attr)
                return result
        except Exception:
            continue
    logger.debug(f"Ни один селектор не сработал для '{selector_key}'")
    return None


def select_all(element, selector_key: str) -> list:
    """Пробует CSS-селекторы из SELECTORS[selector_key], возвращает все найденные элементы."""
    selectors = SELECTORS.get(selector_key, [])
    for selector in selectors:
        try:
            results = element.select(selector)
            if results:
                logger.debug(f"Селектор '{selector}' нашёл {len(results)} элементов для '{selector_key}'")
                return results
        except Exception:
            continue
    logger.debug(f"Ни один селектор не нашёл элементы для '{selector_key}'")
    return []


def parse_llm_json(response: str, defaults: dict = None) -> dict:
    """
    Робастный парсинг JSON из LLM-ответа.
    Пробует: прямой json.loads → удаление markdown fences → regex extraction.
    """
    if defaults is None:
        defaults = {"revenue": 0, "expenses": 0, "profit": 0, "responsibility": 0}
    
    if not response:
        return defaults
    
    text = response.strip()
    
    # Попытка 1: прямой парсинг
    try:
        return json.loads(text)
    except (json.JSONDecodeError, ValueError):
        pass
    
    # Попытка 2: убрать markdown code fences (```json ... ``` или ``` ... ```)
    cleaned = re.sub(r'^```(?:json)?\s*\n?', '', text, flags=re.MULTILINE)
    cleaned = re.sub(r'\n?```\s*$', '', cleaned, flags=re.MULTILINE)
    cleaned = cleaned.strip()
    try:
        return json.loads(cleaned)
    except (json.JSONDecodeError, ValueError):
        pass
    
    # Попытка 3: regex extraction с DOTALL (для вложенных объектов)
    json_match = re.search(r'\{.*\}', text, re.DOTALL)
    if json_match:
        try:
            return json.loads(json_match.group())
        except (json.JSONDecodeError, ValueError):
            pass
    
    logger.warning(f"Не удалось распарсить JSON из LLM-ответа: {text[:200]}")
    return defaults


# Глобальные переменные для graceful shutdown
shutdown_requested = False
intermediate_results = []
results_lock = threading.Lock()
logger = logging.getLogger("avito_scraper")

# Счётчики для статистики обработки
stats_lock = threading.Lock()
stats = {
    "total_processed": 0,
    "brokers_skipped": 0,
    "owners_found": 0,
    "errors": 0,
}

# Глобальная переменная режима headless (устанавливается в main() из args)
headless_mode = True


class AdaptiveRateLimiter:
    """Адаптивный контроль скорости запросов."""
    
    def __init__(self, base_delay=2.0, max_delay=120.0, backoff_factor=1.5, recovery_factor=0.9):
        self.base_delay = base_delay
        self.current_delay = base_delay
        self.max_delay = max_delay
        self.backoff_factor = backoff_factor
        self.recovery_factor = recovery_factor
        self.consecutive_successes = 0
        self._lock = threading.Lock()
    
    def on_success(self):
        """Вызвать после успешного запроса — уменьшить задержку."""
        with self._lock:
            self.consecutive_successes += 1
            if self.consecutive_successes >= 3:
                self.current_delay = max(self.base_delay, self.current_delay * self.recovery_factor)
                self.consecutive_successes = 0
                logger.debug(f"Rate limiter: задержка уменьшена до {self.current_delay:.1f}с")
    
    def on_block(self):
        """Вызвать при блокировке — увеличить задержку."""
        with self._lock:
            self.consecutive_successes = 0
            self.current_delay = min(self.max_delay, self.current_delay * self.backoff_factor)
            logger.warning(f"Rate limiter: задержка увеличена до {self.current_delay:.1f}с")
    
    def wait(self):
        """Подождать текущую задержку (с гауссовым шумом)."""
        with self._lock:
            delay = self.current_delay
        jitter = random.gauss(0, delay * 0.1)
        actual = max(0.5, delay + jitter)
        time.sleep(actual)
    
    def get_delay(self) -> float:
        """Возвращает текущую задержку."""
        with self._lock:
            return self.current_delay


# Глобальный экземпляр rate limiter
rate_limiter = AdaptiveRateLimiter()


def setup_logging(debug: bool = False) -> None:
    """Настройка логирования с использованием rich."""
    level = logging.DEBUG if debug else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        datefmt="[%X]",
        handlers=[RichHandler(rich_tracebacks=True, markup=True)]
    )


def signal_handler(signum, frame):
    """Обработчик сигнала для graceful shutdown."""
    global shutdown_requested
    logger.warning("Получен сигнал прерывания. Сохраняю промежуточные результаты...")
    shutdown_requested = True
    with results_lock:
        if intermediate_results:
            save_to_csv(intermediate_results, "intermediate_results.csv")
            logger.info(f"Промежуточные результаты сохранены в intermediate_results.csv ({len(intermediate_results)} записей)")
    sys.exit(0)


# Регистрация обработчика сигналов
signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)


def call_proxyapi(messages: list, temperature: float = None) -> Optional[str]:
    """
    Вызов LLM через ProxyAPI с retry логикой.
    
    Args:
        messages: Список сообщений для API
        temperature: Температура генерации (None = использовать default API)
    
    Returns:
        Строка ответа или None при ошибке
    """
    url = f"{BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {PROXY_API_KEY}",
        "Content-Type": "application/json"
    }
    payload = {
        "model": MODEL_NAME,
        "messages": messages,
    }
    # Добавить temperature только если явно задана (не None)
    if temperature is not None:
        payload["temperature"] = temperature
    
    retries = 3
    delays = [2, 4, 8]  # Exponential backoff
    
    # Логирование payload на debug уровне для диагностики
    logger.debug(f"LLM payload: model={payload.get('model')}, messages_count={len(payload.get('messages', []))}")
    
    for attempt in range(retries):
        try:
            logger.debug(f"LLM API вызов (попытка {attempt + 1}/{retries})")
            with httpx.Client(timeout=60.0) as client:
                response = client.post(url, headers=headers, json=payload)
                
                if response.status_code == 429:
                    # Rate limit — retry с backoff
                    wait_time = delays[attempt] if attempt < len(delays) else delays[-1]
                    logger.warning(f"Rate limit (429). Ожидание {wait_time}с...")
                    time.sleep(wait_time)
                    continue
                elif response.status_code >= 500:
                    # Серверная ошибка — retry
                    try:
                        error_body = response.text[:500]
                    except Exception:
                        error_body = "нет тела ответа"
                    logger.warning(f"Серверная ошибка ({response.status_code}): {error_body}")
                    if attempt < retries - 1:
                        time.sleep(delays[attempt] if attempt < len(delays) else delays[-1])
                    continue
                elif response.status_code >= 400:
                    # Клиентская ошибка (400, 401, 403...) — НЕ retry, сразу выход
                    try:
                        error_body = response.text[:500]
                    except Exception:
                        error_body = "нет тела ответа"
                    logger.error(f"Ошибка клиента {response.status_code}: {error_body}")
                    return None  # Сразу выход, не retry
                
                # Успешный ответ (2xx)
                data = response.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                logger.debug(f"LLM ответ получен: {content[:100]}...")
                return content
                
        except httpx.TimeoutException:
            logger.warning(f"Timeout при вызове API (попытка {attempt + 1})")
            if attempt < retries - 1:
                time.sleep(delays[attempt])
        except Exception as e:
            logger.error(f"Ошибка при вызове API: {e}")
            if attempt < retries - 1:
                time.sleep(delays[attempt])
    
    logger.error("Все попытки вызова API исчерпаны")
    return None


def load_brokers() -> set:
    """
    Загрузка списка брокеров из файла и CONFIG.
    
    Returns:
        Set нормализованных имён брокеров (lowercase, stripped)
    """
    brokers = set()
    
    # Добавляем из CONFIG
    for name in BROKERS_LIST:
        brokers.add(name.strip().lower())
    
    # Загружаем из файла если существует
    try:
        with open(BROKERS_FILE, "r", encoding="utf-8") as f:
            file_brokers = json.load(f)
            for name in file_brokers:
                brokers.add(name.strip().lower())
        logger.info(f"Загружено {len(brokers)} брокеров из файла и CONFIG")
    except FileNotFoundError:
        logger.info(f"Файл {BROKERS_FILE} не найден, используем только CONFIG список ({len(brokers)} брокеров)")
    except json.JSONDecodeError as e:
        logger.warning(f"Ошибка чтения {BROKERS_FILE}: {e}")
    
    return brokers


def save_brokers(brokers_set: set) -> None:
    """
    Сохранение списка брокеров в JSON-файл.
    
    Args:
        brokers_set: Set имён брокеров для сохранения
    """
    try:
        sorted_brokers = sorted(list(brokers_set))
        with open(BROKERS_FILE, "w", encoding="utf-8") as f:
            json.dump(sorted_brokers, f, ensure_ascii=False, indent=2)
        logger.debug(f"Список брокеров сохранён ({len(sorted_brokers)} записей)")
    except Exception as e:
        logger.error(f"Ошибка сохранения брокеров: {e}")


def validate_url(url: str) -> bool:
    """Проверяет, что URL безопасен для навигации (http/https, домен avito.ru или m.avito.ru)."""
    if not url:
        return False
    try:
        parsed = urlparse(url)
        netloc = parsed.netloc or ''
        return parsed.scheme in ('http', 'https') and ('avito.ru' in netloc or 'm.avito.ru' in netloc)
    except Exception:
        return False


def get_mobile_url(url: str) -> str:
    """Конвертирует URL из десктопной версии в мобильную (m.avito.ru)."""
    return url.replace("://www.avito.ru", "://m.avito.ru").replace("://avito.ru", "://m.avito.ru")


def detect_block(page) -> str:
    """
    Определяет, заблокирована ли страница (CAPTCHA, бан, rate-limit).
    Возвращает: "ok", "captcha", "blocked", "rate_limit", "closed", "unknown"
    """
    try:
        # Проверка доступности page
        current_url = page.url
        
        # 1. Проверяем ВИДИМЫЕ элементы CAPTCHA (не текст в JS)
        captcha_selectors = [
            'iframe[src*="captcha"]',
            'iframe[src*="recaptcha"]', 
            'iframe[src*="hcaptcha"]',
            '.g-recaptcha',
            '#recaptcha',
            '[data-sitekey]',
            '.h-captcha',
            'div[class*="captcha" i]',  # class содержит "captcha" (case-insensitive через CSS)
            'div[id*="captcha" i]',
            'div[class*="challenge"]',
        ]
        
        for selector in captcha_selectors:
            try:
                elem = page.query_selector(selector)
                if elem and elem.is_visible():
                    logger.debug(f"CAPTCHA обнаружена по селектору: {selector}")
                    return "captcha"
            except Exception:
                continue
        
        # 2. Проверяем заголовок страницы на признаки блокировки
        title = page.title().lower()
        if any(word in title for word in ["captcha", "заблокирован", "access denied", "forbidden", "ошибка"]):
            logger.debug(f"Блокировка определена по title: {title}")
            return "blocked"
        
        # 3. Получаем ВИДИМЫЙ текст страницы (не весь HTML с JS!)
        try:
            visible_text = page.evaluate("""
                () => {
                    const body = document.body;
                    if (!body) return '';
                    // Берём только видимый текст, без script/style
                    const clone = body.cloneNode(true);
                    const scripts = clone.querySelectorAll('script, style, noscript');
                    scripts.forEach(s => s.remove());
                    return (clone.innerText || clone.textContent || '').substring(0, 5000).toLowerCase();
                }
            """)
        except Exception:
            visible_text = ""
        
        # 4. Проверяем видимый текст на CAPTCHA (только явные фразы)
        captcha_phrases = [
            "подтвердите, что вы не робот",
            "i'm not a robot",
            "are you a robot",
            "пройдите проверку",
            "докажите, что вы не робот",
            "введите символы",
            "введите текст с картинки",
        ]
        for phrase in captcha_phrases:
            if phrase in visible_text:
                logger.debug(f"CAPTCHA в тексте: '{phrase}'")
                return "captcha"
        
        # 5. Проверяем блокировку (только явные фразы)
        block_phrases = [
            "доступ ограничен",
            "доступ к ресурсу ограничен",
            "access denied",
            "403 forbidden",
            "вы были заблокированы",
            "ip заблокирован",
            "доступ запрещён",
        ]
        for phrase in block_phrases:
            if phrase in visible_text:
                logger.debug(f"Блокировка: '{phrase}'")
                return "blocked"
        
        # 6. Проверяем rate-limit
        rate_phrases = [
            "слишком много запросов",
            "too many requests",
            "повторите попытку позже",
            "превышен лимит запросов",
        ]
        for phrase in rate_phrases:
            if phrase in visible_text:
                logger.debug(f"Rate limit: '{phrase}'")
                return "rate_limit"
        
        # 7. Проверяем что страница содержит хоть какой-то контент Avito
        # (не совсем пустая и не error page)
        if len(visible_text.strip()) < 100:
            # Страница почти пустая — возможно ещё загружается
            # Подождём немного и проверим ещё раз
            time.sleep(2)
            try:
                visible_text2 = page.evaluate("""
                    () => {
                        const body = document.body;
                        if (!body) return '';
                        const clone = body.cloneNode(true);
                        clone.querySelectorAll('script, style, noscript').forEach(s => s.remove());
                        return (clone.innerText || clone.textContent || '').substring(0, 5000).toLowerCase();
                    }
                """)
                if len(visible_text2.strip()) < 100:
                    logger.debug(f"Страница почти пустая ({len(visible_text2)} символов)")
                    return "blocked"
            except Exception:
                return "blocked"
        
        return "ok"
        
    except Exception as e:
        error_msg = str(e).lower()
        if "closed" in error_msg or "target" in error_msg:
            logger.warning(f"Страница/контекст закрыты: {e}")
            return "closed"
        logger.warning(f"Ошибка при проверке блокировки: {e}")
        return "unknown"


def handle_captcha(page, captcha_api_key=None, captcha_service="2captcha") -> bool:
    """
    Обрабатывает CAPTCHA.
    Если есть API ключ — пытается решить автоматически через 2Captcha/AntiCaptcha.
    Если нет — ставит паузу и ждёт ручного решения (headful mode).
    
    Возвращает True если CAPTCHA решена, False если нет.
    """
    if captcha_api_key:
        logger.info("Попытка автоматического решения CAPTCHA...")
        try:
            # Получить sitekey из страницы
            sitekey = None
            # reCAPTCHA
            recaptcha_elem = page.query_selector('[data-sitekey]')
            if recaptcha_elem:
                sitekey = recaptcha_elem.get_attribute('data-sitekey')
            
            if sitekey and captcha_service == "2captcha":
                # Вызов 2Captcha API
                # Отправить задачу
                resp = httpx.post("http://2captcha.com/in.php", params={
                    "key": captcha_api_key,
                    "method": "userrecaptcha",
                    "googlekey": sitekey,
                    "pageurl": page.url,
                    "json": 1
                }, timeout=30)
                data = resp.json()
                if data.get("status") == 1:
                    task_id = data["request"]
                    # Ждать результат (до 120 сек)
                    for _ in range(24):
                        time.sleep(5)
                        result = httpx.get("http://2captcha.com/res.php", params={
                            "key": captcha_api_key,
                            "action": "get",
                            "id": task_id,
                            "json": 1
                        }, timeout=30).json()
                        if result.get("status") == 1:
                            token = result["request"]
                            # Вставить токен в форму
                            page.evaluate(f'document.getElementById("g-recaptcha-response").innerHTML="{token}"')
                            page.evaluate("document.querySelector('form').submit()")
                            time.sleep(3)
                            return detect_block(page) == "ok"
                        elif result.get("request") != "CAPCHA_NOT_READY":
                            break
            
            logger.warning("Не удалось автоматически решить CAPTCHA")
            return False
        except Exception as e:
            logger.error(f"Ошибка при решении CAPTCHA: {e}")
            return False
    else:
        # Ручной режим: поведение зависит от headless_mode
        if not headless_mode:
            # Headful режим — браузер с окном, пользователь может решить CAPTCHA
            logger.warning("=" * 60)
            logger.warning("⚠️  ОБНАРУЖЕНА CAPTCHA! Решите её в окне браузера.")
            logger.warning("   Ожидание до 120 секунд...")
            logger.warning("=" * 60)
            for _ in range(24):  # 24 * 5 = 120 сек
                time.sleep(5)
                # Проверяем что page всё ещё доступна перед вызовом detect_block
                try:
                    current_url = page.url
                    logger.debug(f"Проверка CAPTCHA... URL: {current_url}")
                except Exception:
                    logger.warning("Page стала недоступна во время ожидания CAPTCHA")
                    return False
                
                status = detect_block(page)
                if status == "ok":
                    logger.info("✅ CAPTCHA решена вручную!")
                    return True
                elif status == "closed":
                    logger.warning("Страница была закрыта/перенаправлена после решения CAPTCHA")
                    return False
                elif status == "unknown":
                    # Возможно страница ещё грузится, подождём
                    logger.debug("Статус unknown, продолжаем ожидание...")
                    continue
                # "captcha" — ещё не решена, продолжаем ждать
            logger.warning("Время ожидания истекло")
            return False
        else:
            # Headless режим — нет окна, предупреждаем о необходимости --headful
            logger.warning("=" * 60)
            logger.warning("⚠️  ОБНАРУЖЕНА CAPTCHA! Браузер работает в headless режиме.")
            logger.warning("   Для ручного решения CAPTCHA используйте --headful")
            logger.warning("   (для автоматического решения укажите --captcha-key)")
            logger.warning("   Ожидание 60 секунд...")
            logger.warning("=" * 60)
            time.sleep(60)
            status = detect_block(page)
            return status == "ok"


def safe_goto(page, url: str, retries: int = 3) -> bool:
    """
    Безопасный переход на страницу с retry логикой, детекцией блокировок,
    адаптивным rate-limiting и fallback на мобильную версию.
    
    Args:
        page: Playwright page object
        url: URL для перехода
        retries: Количество попыток
    
    Returns:
        True если переход успешен, False иначе
    """
    if not validate_url(url):
        logger.warning(f"Невалидный URL для навигации: {url}")
        return False
    
    # Читаем настройки CAPTCHA из глобального CONFIG
    captcha_api_key = CAPTCHA_API_KEY
    captcha_service = CAPTCHA_SERVICE
    
    success = False
    
    for attempt in range(retries):
        try:
            # Адаптивная задержка перед запросом
            rate_limiter.wait()
            
            logger.debug(f"Переход на {url} (попытка {attempt + 1}/{retries})")
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            
            # Проверка статуса страницы
            status = detect_block(page)
            
            if status == "captcha":
                logger.warning(f"CAPTCHA обнаружена на {url}")
                rate_limiter.on_block()
                solved = handle_captcha(page, captcha_api_key, captcha_service)
                if not solved:
                    # Проверить, жива ли page после неудачной CAPTCHA
                    try:
                        page.url  # Простая проверка доступности
                    except Exception:
                        logger.error("Page закрыта после CAPTCHA, невозможно продолжить")
                        return False
                    # Page жива но CAPTCHA не решена — retry
                    logger.error("CAPTCHA не решена, повторяем...")
                    continue
                rate_limiter.on_success()
            elif status == "closed":
                logger.error(f"Страница/контекст закрыты при загрузке: {url}")
                return False  # Не retry, сразу выход
            elif status == "unknown":
                logger.warning(f"Неизвестный статус страницы: {url}, повторяем...")
                rate_limiter.on_block()
                human_delay(2, 4)
                continue  # retry
            elif status == "blocked":
                logger.error(f"Страница заблокирована: {url}")
                rate_limiter.on_block()
                human_delay(2, 4)
                continue  # retry
            elif status == "rate_limit":
                logger.warning(f"Rate limit на {url}, ожидание...")
                rate_limiter.on_block()
                time.sleep(random.uniform(30, 60))
                continue  # retry
            
            # Страница загружена успешно
            rate_limiter.on_success()
            
            # Human-like delay после загрузки (гауссово распределение)
            human_delay(2, 5)
            
            # Реалистичный скролл страницы
            human_scroll(page)
            
            # Движения мыши для имитации человека
            human_mouse_move(page)
            
            success = True
            return True
            
        except PlaywrightTimeout:
            logger.warning(f"Timeout при загрузке {url} (попытка {attempt + 1})")
            rate_limiter.on_block()
            if attempt < retries - 1:
                human_delay(2, 4)
        except Exception as e:
            error_msg = str(e).lower()
            # Обработка TargetClosedError — page/context закрыты
            if "closed" in error_msg or "target" in error_msg:
                logger.error(f"Page/context закрыты, невозможно навигировать: {url}")
                return False  # Не retry, сразу выход
            logger.error(f"Ошибка при переходе на {url}: {e}")
            rate_limiter.on_block()
            if attempt < retries - 1:
                human_delay(2, 4)
    
    # Fallback на мобильную версию после исчерпания попыток
    if not success and "avito.ru" in url and "m.avito.ru" not in url:
        mobile_url = get_mobile_url(url)
        logger.info(f"Пробуем мобильную версию: {mobile_url}")
        try:
            rate_limiter.wait()
            page.goto(mobile_url, wait_until="domcontentloaded", timeout=30000)
            status = detect_block(page)
            if status == "ok":
                rate_limiter.on_success()
                human_delay(2, 4)
                human_scroll(page)
                return True
            else:
                rate_limiter.on_block()
        except Exception as e:
            error_msg = str(e).lower()
            if "closed" in error_msg or "target" in error_msg:
                logger.error(f"Page/context закрыты при загрузке мобильной версии: {mobile_url}")
                return False
            logger.debug(f"Мобильная версия тоже не загрузилась: {e}")
    
    return False


def parse_price(price_text: str) -> int:
    """
    Парсинг цены из текста в число.
    
    Args:
        price_text: Строка с ценой (например "1 500 000 ₽")
    
    Returns:
        Цена как int или 0 при ошибке
    """
    if not price_text:
        return 0
    try:
        # Удаляем всё кроме цифр
        clean = re.sub(r'[^\d]', '', price_text)
        return int(clean) if clean else 0
    except (ValueError, TypeError):
        return 0


def collect_listings(page, search_url: str, price_min: int) -> list:
    """
    Сбор карточек объявлений со страниц поиска с пагинацией.
    
    Args:
        page: Playwright page object
        search_url: URL страницы поиска Avito
        price_min: Минимальная цена для фильтрации
    
    Returns:
        Список словарей с данными карточек
    """
    all_listings = []
    current_page = 1
    base_url = search_url
    
    # Progress bar для пагинации
    with Progress(
        SpinnerColumn(),
        TextColumn("[bold blue]Сбор страниц"),
        BarColumn(),
        TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        TextColumn("стр. {task.completed}/{task.total}"),
        TextColumn("| карточек: {task.fields[cards]}"),
        TimeRemainingColumn(),
    ) as pagination_progress:
        page_task = pagination_progress.add_task("Сбор страниц", total=MAX_PAGES, cards=0)
        
        while current_page <= MAX_PAGES:
            if shutdown_requested:
                break
            
            # Формируем URL с пагинацией
            if current_page == 1:
                page_url = base_url
            else:
                if "?" in base_url:
                    page_url = f"{base_url}&p={current_page}"
                else:
                    page_url = f"{base_url}?p={current_page}"
            
            logger.info(f"Загрузка страницы {current_page}: {page_url}")
            
            if not safe_goto(page, page_url):
                logger.error(f"Не удалось загрузить страницу {current_page}")
                break
            
            # Парсим HTML (с защитой от закрытой страницы)
            try:
                html = page.content()
            except Exception as e:
                logger.error(f"Не удалось получить HTML страницы {current_page}: {e}")
                break
            soup = BeautifulSoup(html, "lxml")
            
            # Ищем карточки объявлений
            cards = select_all(soup, "search_cards")
            
            if not cards:
                logger.info(f"Страница {current_page}: карточки не найдены, завершаем")
                break
            
            logger.debug(f"Найдено {len(cards)} карточек на странице {current_page}")
            
            # Имитация чтения страницы перед парсингом
            human_delay(0.5, 1.5)
            
            page_listings = []
            for card in cards:
                try:
                    # Извлекаем название
                    title_elem = select_first(card, "card_title")
                    title = title_elem.get_text(strip=True) if title_elem else ""
                    
                    # Фильтрация мусорных заголовков типа "Ещё 5 фото" (текст кнопки/оверлея)
                    if title and ("ещё" in title.lower() and "фото" in title.lower()):
                        logger.debug(f"Пропуск мусорного title: {title}")
                        continue
                    
                    # Извлекаем URL
                    url_elem = select_first(card, "card_url")
                    item_url = ""
                    if url_elem and url_elem.get("href"):
                        href = url_elem.get("href")
                        if href.startswith("/"):
                            item_url = f"https://www.avito.ru{href}"
                        else:
                            item_url = href
                    
                    # Валидация URL
                    if item_url and not validate_url(item_url):
                        logger.debug(f"Пропуск карточки с невалидным URL: {item_url}")
                        continue
                    
                    # Извлекаем цену
                    price = 0
                    price_meta = select_first(card, "card_price_meta")
                    if price_meta and price_meta.get("content"):
                        price = parse_price(price_meta.get("content"))
                    else:
                        price_elem = select_first(card, "card_price")
                        if price_elem:
                            price = parse_price(price_elem.get_text())
                    
                    # Пропускаем если цена ниже минимальной (только если price_min > 0)
                    if price_min > 0 and price > 0 and price < price_min:
                        logger.debug(f"Пропуск (цена {price:,} < {price_min:,}): {title[:50]}")
                        continue
                    
                    if title and item_url:
                        page_listings.append({
                            "title": title,
                            "price": price,
                            "url": item_url
                        })
                        
                except Exception as e:
                    logger.debug(f"Ошибка парсинга карточки: {e}")
                    continue
            
            if not page_listings:
                logger.info(f"Страница {current_page}: нет подходящих карточек, завершаем пагинацию")
                break
            
            all_listings.extend(page_listings)
            logger.info(f"Страница {current_page}: добавлено {len(page_listings)} карточек (всего: {len(all_listings)})")
            
            # Обновляем progress bar
            pagination_progress.update(page_task, completed=current_page, cards=len(all_listings))
            
            # Небольшая пауза перед переходом на следующую страницу
            human_delay(1.0, 2.5)
            
            # Проверяем наличие следующей страницы
            next_btn = select_first(soup, "pagination_next")
            if not next_btn:
                logger.info("Следующая страница не найдена, завершаем пагинацию")
                break
            
            current_page += 1
        
        # Когда закончили — установить прогресс в 100%
        pagination_progress.update(page_task, completed=MAX_PAGES, cards=len(all_listings))
    
    return all_listings


def collect_listings_api(cookies_dict: dict = None, search_url: str = None, price_min: int = 0) -> list:
    """
    Собирает карточки через внутренний API Avito /web/1/main/items.
    Перенесено из avito_scraper01.py — рабочая логика (2841 карточка, 0 блокировок).
    
    Особенности:
    - Парсит фильтры (f, cd) из search_url и передаёт в API
    - offset-пагинация (не page)
    - HTTP/2 отключён (http2=False)
    - Retry-логика с exponential backoff + jitter при 403/429
    - Извлекает seller_name из JSON API (все 17 ключей)
    
    Возвращает: список dict с ключами {item_id, title, price, url, seller_name}
    """
    all_items = []
    total_raw = 0
    total_with_url = 0
    total_with_seller = 0
    offset = 0
    
    # Формируем заголовки с cookies
    headers = build_inner_api_headers(cookies_dict, search_url or SEARCH_URL)
    
    logger.info(f"INNER API: сбор через {INNER_API_ENDPOINT}")
    logger.info(f"URL поиска: {search_url or SEARCH_URL}")
    
    # ВАЖНО: http2=False — исправляет ConnectionTerminated
    with httpx.Client(
        headers=headers,
        timeout=25.0,
        http2=False,  # КРИТИЧНО: HTTP/2 вызывает ошибки
        follow_redirects=True,
        limits=httpx.Limits(max_keepalive_connections=5, max_connections=10)
    ) as client:
        # Прогрев cookie/jar
        try:
            client.get("https://www.avito.ru/")
        except Exception as e:
            logger.debug(f"Прогрев cookie: {e}")
        
        with Progress(
            SpinnerColumn(),
            TextColumn("[bold blue]Сбор страниц (API)"),
            BarColumn(),
            TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
            TextColumn("стр. {task.completed}/{task.total}"),
            TextColumn("| карточек: {task.fields[cards]}"),
            TimeRemainingColumn(),
        ) as pagination_progress:
            page_task = pagination_progress.add_task("Сбор страниц", total=MAX_PAGES, cards=0)
            
            for page_num in range(1, MAX_PAGES + 1):
                if shutdown_requested:
                    break
                
                # Формируем параметры с фильтрами из URL поиска
                params = build_inner_api_params(search_url or SEARCH_URL, offset)
                logger.debug(f"INNER API страница {page_num}: params={params}")
                
                response = None
                max_attempts = max(1, INNER_API_RETRY_COUNT + 1)
                
                # Retry-логика с exponential backoff + jitter
                for attempt in range(1, max_attempts + 1):
                    try:
                        response = client.get(INNER_API_ENDPOINT, params=params)
                        
                        if response.status_code not in (403, 429):
                            break
                        
                        if attempt < max_attempts:
                            wait_time = (
                                INNER_API_RETRY_BASE_DELAY_SEC * (2 ** (attempt - 1))
                                + random.uniform(0, INNER_API_RETRY_JITTER_SEC)
                            )
                            logger.warning(
                                f"INNER API вернул {response.status_code} на странице {page_num} "
                                f"(попытка {attempt}/{max_attempts}). Ждём {wait_time:.1f}с..."
                            )
                            # Обновляем сессию: прогрев cookies
                            try:
                                client.cookies.clear()
                                client.get("https://www.avito.ru/")
                            except Exception as session_err:
                                logger.debug(f"Не удалось обновить сессию: {session_err}")
                            time.sleep(wait_time)
                            continue
                        
                        logger.warning(
                            f"INNER API вернул {response.status_code} на странице {page_num} "
                            f"после {max_attempts} попыток. Используем уже собранные ({len(all_items)})."
                        )
                        break
                    
                    except Exception as e:
                        logger.error(f"INNER API ошибка на странице {page_num}: {e}")
                        break
                
                # Проверка ответа
                if response is None:
                    logger.warning(f"INNER API: пустой ответ на странице {page_num}, завершаем")
                    break
                if response.status_code in (403, 429):
                    logger.warning(f"INNER API: блокировка ({response.status_code}), завершаем")
                    break
                if response.status_code >= 400:
                    logger.error(f"INNER API ошибка {response.status_code}: {response.text[:200]}")
                    break
                
                # Парсинг JSON
                try:
                    payload = response.json()
                except Exception as e:
                    logger.error(f"INNER API: не удалось распарсить JSON: {e}")
                    break
                
                result = payload.get("result", {}) if isinstance(payload, dict) else {}
                items = result.get("items") or payload.get("items") or []
                
                if not items:
                    logger.info(f"INNER API страница {page_num}: 0 карточек, завершаем пагинацию")
                    break
                
                # Обработка карточек
                page_count = 0
                page_with_seller = 0
                total_raw += len(items)
                
                for raw_item in items:
                    listing = normalize_inner_api_item(raw_item)
                    
                    item_url = listing["url"]
                    title = listing["title"]
                    price = listing["price"]
                    seller_name = listing["seller_name"]
                    item_id = listing["id"]
                    
                    # Пропускаем если нет URL
                    if not item_url or not validate_url(item_url):
                        continue
                    
                    total_with_url += 1
                    
                    if seller_name:
                        total_with_seller += 1
                        page_with_seller += 1
                    
                    all_items.append({
                        "item_id": item_id,
                        "title": title,
                        "price": price,
                        "url": item_url,
                        "seller_name": seller_name,
                    })
                    page_count += 1
                
                logger.info(
                    f"INNER API страница {page_num}: сырых={len(items)}, "
                    f"с URL={page_count}, с продавцом={page_with_seller} "
                    f"(всего: {len(all_items)})"
                )
                
                pagination_progress.update(page_task, completed=page_num, cards=len(all_items))
                
                # Обновляем offset для следующей страницы
                offset += INNER_API_PAGE_LIMIT
                
                # Небольшая пауза между запросами
                human_delay(0.5, 1.5)
            
            pagination_progress.update(page_task, completed=MAX_PAGES, cards=len(all_items))
    
    logger.info(
        f"Итог INNER API: сырых={total_raw}, с URL={total_with_url}, "
        f"с продавцом={total_with_seller}, итого={len(all_items)}"
    )
    return all_items


def is_broker(seller_name: str, brokers_set: set) -> bool:
    """Проверяет, является ли продавец брокером (по имени)."""
    if not seller_name:
        return False
    normalized = seller_name.strip().lower()
    return normalized in brokers_set


def classify_seller(page, seller_name: str, seller_url: str, brokers_set: set, seller_cache: dict,
                    brokers_lock: threading.Lock = None, cache_lock: threading.Lock = None) -> str:
    """
    Субагент №1: Классификация продавца (BROKER/OWNER).
    
    Args:
        page: Playwright page object
        seller_name: Имя продавца
        seller_url: URL профиля продавца
        brokers_set: Set известных брокеров
        seller_cache: Кэш результатов классификации
        brokers_lock: Lock для доступа к brokers_set
        cache_lock: Lock для доступа к seller_cache
    
    Returns:
        "BROKER" или "OWNER"
    """
    normalized_name = seller_name.strip().lower()
    
    # Проверка в списке известных брокеров (thread-safe)
    if brokers_lock:
        with brokers_lock:
            if normalized_name in brokers_set:
                logger.debug(f"Продавец '{seller_name}' найден в списке брокеров")
                return "BROKER"
    else:
        if normalized_name in brokers_set:
            logger.debug(f"Продавец '{seller_name}' найден в списке брокеров")
            return "BROKER"
    
    # Проверка в кэше (thread-safe)
    if cache_lock:
        with cache_lock:
            if seller_url in seller_cache:
                logger.debug(f"Продавец '{seller_name}' найден в кэше: {seller_cache[seller_url]}")
                return seller_cache[seller_url]
    else:
        if seller_url in seller_cache:
            logger.debug(f"Продавец '{seller_name}' найден в кэше: {seller_cache[seller_url]}")
            return seller_cache[seller_url]
    
    # Загружаем страницу профиля
    if not safe_goto(page, seller_url):
        logger.warning(f"Не удалось загрузить профиль {seller_url}, считаем владельцем")
        return "OWNER"
    
    # Имитация чтения профиля
    simulate_reading(page, 1.0, 2.5)
    
    html = page.content()
    soup = BeautifulSoup(html, "lxml")
    
    # Собираем объявления продавца
    listings_text = []
    
    # Активные объявления
    active_items = select_all(soup, "profile_listings")
    for item in active_items[:20]:  # Берём до 20 объявлений
        title_elem = select_first(item, "profile_item_title")
        if title_elem:
            listings_text.append(title_elem.get_text(strip=True))
    
    # Пробуем открыть вкладку "Завершённые"
    try:
        closed_tab = page.query_selector('button:has-text("Завершённые")') or page.query_selector('[data-marker="tabs"] button:nth-child(2)')
        if closed_tab:
            closed_tab.click()
            human_delay(1, 2)
            
            html_closed = page.content()
            soup_closed = BeautifulSoup(html_closed, "lxml")
            closed_items = select_all(soup_closed, "profile_listings")[:10]
            for item in closed_items:
                title_elem = select_first(item, "profile_item_title")
                if title_elem:
                    listings_text.append(f"[завершённое] {title_elem.get_text(strip=True)}")
    except Exception as e:
        logger.debug(f"Не удалось получить завершённые объявления: {e}")
    
    # Если мало объявлений — считаем владельцем
    if len(listings_text) < 2:
        logger.debug(f"У продавца '{seller_name}' мало объявлений, считаем владельцем")
        if cache_lock:
            with cache_lock:
                seller_cache[seller_url] = "OWNER"
        else:
            seller_cache[seller_url] = "OWNER"
        return "OWNER"
    
    # Формируем промт для LLM
    listings_combined = "\n".join(f"- {item}" for item in listings_text)
    prompt = f"""Ты — эксперт по классификации продавцов на Avito.
Имя продавца: "{seller_name}"

Вот список его объявлений (активные и завершённые):
{listings_combined}

ПРАВИЛА:
1. Если среди объявлений есть НЕСКОЛЬКО в категории "Готовый бизнес" или продажа бизнеса — это БРОКЕР.
2. Если объявления разнородные (бытовые товары, электроника, животные, хобби) и только ОДНО про бизнес (текущее) — это ВЛАДЕЛЕЦ.
3. Если имя продавца похоже на название компании/агентства — скорее БРОКЕР.

Ответь ОДНИМ словом: BROKER или OWNER"""

    messages = [{"role": "user", "content": prompt}]
    response = call_proxyapi(messages)
    
    # Парсим ответ
    result = "OWNER"  # Default
    if response:
        response_upper = response.upper()
        if "BROKER" in response_upper:
            result = "BROKER"
        elif "OWNER" in response_upper:
            result = "OWNER"
    
    # Сохраняем результат (thread-safe)
    if cache_lock:
        with cache_lock:
            seller_cache[seller_url] = result
    else:
        seller_cache[seller_url] = result
    
    # Если брокер — добавляем в список (thread-safe)
    if result == "BROKER":
        if brokers_lock:
            with brokers_lock:
                brokers_set.add(normalized_name)
                save_brokers(brokers_set)
        else:
            brokers_set.add(normalized_name)
            save_brokers(brokers_set)
        logger.info(f"Новый брокер добавлен в список: {seller_name}")
    
    return result


def analyze_financials(card_data: dict) -> dict:
    """
    Анализирует финансовые данные карточки через LLM.
    
    Args:
        card_data: dict с title, description, price
    
    Returns:
        {revenue, expenses, profit, responsibility}
    """
    defaults = {"revenue": 0, "expenses": 0, "profit": 0, "responsibility": 0}
    
    card_text = f"{card_data.get('title', '')}\n{card_data.get('description', '')}"
    if not card_text.strip():
        return defaults
    
    prompt = f"""Проанализируй описание карточки бизнеса на Avito.

Текст карточки:
{card_text[:3000]}

Извлеки следующие поля:
- revenue (Выручка в месяц, число в рублях, без пробелов)
- expenses (Расходы в месяц, число в рублях)  
- profit (Чистая прибыль в месяц, число в рублях)

ПРАВИЛА определения ответственности (responsibility):
- Если revenue, expenses ИЛИ profit равно 0, 1, пустое или не указано → responsibility = 0
- Иначе → responsibility = 1

Ответь СТРОГО в формате JSON (без markdown):
"revenue": 150000, "expenses": 80000, "profit": 70000, "responsibility": 1"""

    messages = [{"role": "user", "content": prompt}]
    response = call_proxyapi(messages)
    
    if response:
        llm_data = parse_llm_json(response)
        return {
            "revenue": int(llm_data.get("revenue", 0) or 0),
            "expenses": int(llm_data.get("expenses", 0) or 0),
            "profit": int(llm_data.get("profit", 0) or 0),
            "responsibility": int(llm_data.get("responsibility", 0) or 0),
        }
    
    return defaults


def analyze_business_card(page, card_url: str) -> Optional[dict]:
    """
    Субагент №2: Анализ карточки бизнеса.
    
    Args:
        page: Playwright page object
        card_url: URL карточки объявления
    
    Returns:
        Словарь с данными карточки или None при ошибке
    """
    if not safe_goto(page, card_url):
        logger.error(f"Не удалось загрузить карточку {card_url}")
        return None
    
    # Имитация чтения карточки бизнеса
    simulate_reading(page, 1.5, 3.0)
    
    html = page.content()
    soup = BeautifulSoup(html, "lxml")
    
    result = {
        "url": card_url,
        "title": "",
        "price": 0,
        "ad_number": "",
        "date": "",
        "views_total": 0,
        "views_today": 0,
        "seller_name": "",
        "seller_url": "",
        "revenue": 0,
        "expenses": 0,
        "profit": 0,
        "responsibility": 0
    }
    
    try:
        # Название бизнеса
        title_elem = select_first(soup, "business_title")
        if title_elem:
            result["title"] = title_elem.get_text(strip=True)
        
        # Цена
        price_elem = select_first(soup, "business_price")
        if price_elem:
            result["price"] = parse_price(price_elem.get_text())
        
        # Номер объявления
        page_text = soup.get_text()
        ad_match = re.search(r'№\s*(\d+)', page_text)
        if ad_match:
            result["ad_number"] = ad_match.group(1)
        
        # Дата размещения
        date_elem = select_first(soup, "business_date")
        if date_elem:
            result["date"] = date_elem.get_text(strip=True)
        
        # Просмотры
        views_match = re.search(r'(\d[\d\s]*)\s*просмотр', page_text.replace('\xa0', ' '))
        if views_match:
            result["views_total"] = int(re.sub(r'\s', '', views_match.group(1)))
        
        today_match = re.search(r'\+\s*(\d+)\s*сегодня', page_text)
        if today_match:
            result["views_today"] = int(today_match.group(1))
        
        # Имя и URL продавца
        seller_elem = select_first(soup, "seller_name")
        if seller_elem:
            result["seller_name"] = seller_elem.get_text(strip=True)
            href = seller_elem.get("href")
            if href:
                if href.startswith("/"):
                    result["seller_url"] = f"https://www.avito.ru{href}"
                else:
                    result["seller_url"] = href
        
        # Альтернативный поиск продавца
        if not result["seller_name"]:
            seller_block = select_first(soup, "seller_block")
            if seller_block:
                seller_link = seller_block.select_one('a')
                if seller_link:
                    result["seller_name"] = seller_link.get_text(strip=True)
                    href = seller_link.get("href")
                    if href and not result["seller_url"]:
                        result["seller_url"] = f"https://www.avito.ru{href}" if href.startswith("/") else href
        
        # Блок описания для анализа
        description_elem = select_first(soup, "business_description")
        description_text = description_elem.get_text(strip=True) if description_elem else ""
        
        # Ищем структурированные параметры
        params_block = select_all(soup, "business_params")
        params_text = " ".join(p.get_text(strip=True) for p in params_block)
        
        card_text = f"{result['title']}\n{description_text}\n{params_text}"
        
        # Вызываем LLM для анализа финансовых данных
        if card_text.strip():
            prompt = f"""Проанализируй описание карточки бизнеса на Avito.

Текст карточки:
{card_text[:3000]}

Извлеки следующие поля:
- revenue (Выручка в месяц, число в рублях, без пробелов)
- expenses (Расходы в месяц, число в рублях)  
- profit (Чистая прибыль в месяц, число в рублях)

ПРАВИЛА определения ответственности (responsibility):
- Если revenue, expenses ИЛИ profit равно 0, 1, пустое или не указано → responsibility = 0
- Иначе → responsibility = 1

Ответь СТРОГО в формате JSON (без markdown):
{{"revenue": 150000, "expenses": 80000, "profit": 70000, "responsibility": 1}}"""

            messages = [{"role": "user", "content": prompt}]
            response = call_proxyapi(messages)
            
            if response:
                # Робастный парсинг JSON из LLM-ответа
                llm_data = parse_llm_json(response)
                result["revenue"] = int(llm_data.get("revenue", 0) or 0)
                result["expenses"] = int(llm_data.get("expenses", 0) or 0)
                result["profit"] = int(llm_data.get("profit", 0) or 0)
                result["responsibility"] = int(llm_data.get("responsibility", 0) or 0)
        
    except Exception as e:
        logger.error(f"Ошибка анализа карточки {card_url}: {e}")
        return None
    
    return result


def print_final_statistics(results: list, stats: dict, total_listings: int) -> None:
    """Выводит подробную финальную статистику в консоль."""
    console = Console()
    console.print()
    console.print("=" * 60, style="bold")
    console.print("  ИТОГОВАЯ СТАТИСТИКА", style="bold cyan")
    console.print("=" * 60, style="bold")
    console.print(f"  Всего карточек собрано:        {total_listings}")
    # Поддержка обоих форматов: старый (total_processed, brokers_skipped, owners_found) и новый (total, brokers, owners)
    total_processed = stats.get('total', stats.get('total_processed', 0))
    brokers_count = stats.get('brokers', stats.get('brokers_skipped', 0))
    owners_count = stats.get('owners', stats.get('owners_found', 0))
    errors_count = stats.get('errors', 0)
    skipped_price = stats.get('skipped_price', 0)
    console.print(f"  Обработано:                    {total_processed}")
    console.print(f"  ├── Брокеры (пропущены):       {brokers_count}", style="yellow")
    console.print(f"  ├── Владельцы (в результатах):  {owners_count}", style="green")
    if skipped_price > 0:
        console.print(f"  ├── Пропущено по цене:      {skipped_price}", style="dim")
    console.print(f"  └── Ошибки обработки:          {errors_count}", style="red" if errors_count > 0 else "dim")
    
    if results:
        prices = [r.get("price", 0) for r in results if r.get("price", 0) > 0]
        responsible = sum(1 for r in results if r.get("responsibility", 0) == 1)
        
        if prices:
            console.print(f"\n  Диапазон цен:   {min(prices):,} ₽ — {max(prices):,} ₽")
            console.print(f"  Средняя цена:   {sum(prices) // len(prices):,} ₽")
        console.print(f"  С финансовыми данными: {responsible}/{len(results)}")
    
    console.print("=" * 60, style="bold")
    console.print()


def display_results_table(results: list) -> None:
    """
    Отображение результатов в виде таблицы с использованием rich.
    
    Args:
        results: Список словарей с данными карточек
    """
    if not results:
        logger.info("Нет результатов для отображения")
        return
    
    console = Console()
    table = Table(title="Готовый бизнес — Краснодар (только владельцы)", show_lines=True)
    table.add_column("Название", style="bold cyan", max_width=30)
    table.add_column("Цена", style="green", justify="right")
    table.add_column("Ссылка", style="blue", max_width=50)
    table.add_column("Дата", style="yellow")
    table.add_column("Просм.", justify="right")
    table.add_column("Сегодня", justify="right")
    table.add_column("Отв.", justify="center")  # responsibility flag
    
    for r in results:
        resp_icon = "✅" if r.get("responsibility", 0) == 1 else "⚠️"
        table.add_row(
            r.get("title", "—")[:30],
            f"{r.get('price', 0):,} ₽",
            r.get("url", "—")[:50],
            r.get("date", "—"),
            str(r.get("views_total", "—")),
            str(r.get("views_today", "—")),
            resp_icon
        )
    
    console.print(table)


def save_to_csv(results: list, filename: str) -> None:
    """
    Сохранение результатов в CSV-файл.
    
    Args:
        results: Список словарей с данными карточек
        filename: Имя выходного файла
    """
    if not results:
        logger.info("Нет данных для сохранения в CSV")
        return
    
    fieldnames = [
        "title", "price", "url", "ad_number", "date",
        "views_total", "views_today", "responsibility",
        "revenue", "expenses", "profit"
    ]
    
    try:
        with open(filename, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(results)
        logger.info(f"Результаты сохранены в {filename}")
    except Exception as e:
        logger.error(f"Ошибка сохранения CSV: {e}")


def parse_args():
    """
    Парсинг аргументов командной строки.
    
    Returns:
        Namespace с аргументами
    """
    parser = argparse.ArgumentParser(
        description="Avito Business Scraper — скрейпер объявлений 'Готовый бизнес'",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument(
        "--price-min",
        type=int,
        default=None,
        help=f"Минимальная цена (default: {PRICE_MIN:,} ₽)"
    )
    parser.add_argument(
        "--search-url",
        type=str,
        default=None,
        help="URL поиска Avito"
    )
    parser.add_argument(
        "--output",
        type=str,
        default=None,
        help=f"Файл результатов CSV (default: {OUTPUT_CSV})"
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Включить debug-логирование"
    )
    parser.add_argument(
        "--proxy",
        type=str,
        default=None,
        help="URL прокси (HTTP/SOCKS5). Пример: http://user:pass@proxy.example.com:8080"
    )
    parser.add_argument(
        "--captcha-key",
        type=str,
        default=None,
        help="API-ключ для автоматического решения CAPTCHA (2Captcha/AntiCaptcha)"
    )
    parser.add_argument(
        "--headful",
        action="store_true",
        help="Запуск браузера с окном (для ручного прохождения CAPTCHA)"
    )
    return parser.parse_args()


# Многопоточность убрана — Playwright sync API работает только в главном потоке


# ===================== ANTI-DETECT FUNCTIONS =====================
def random_viewport():
    """Генерирует случайный реалистичный viewport с небольшим jitter."""
    base_widths = [1920, 1680, 1536, 1440, 1366]
    base_heights = [1080, 1050, 864, 900, 768]
    idx = random.randint(0, len(base_widths) - 1)
    return {
        "width": base_widths[idx] + random.randint(-10, 10),
        "height": base_heights[idx] + random.randint(-10, 10),
    }


def human_delay(min_sec=1.0, max_sec=3.0):
    """Задержка с гауссовым распределением (более реалистично чем uniform)."""
    mean = (min_sec + max_sec) / 2
    std = (max_sec - min_sec) / 4
    delay = max(min_sec, min(max_sec, random.gauss(mean, std)))
    time.sleep(delay)


def human_mouse_move(page):
    """Имитация случайных движений мыши по странице."""
    try:
        viewport = page.viewport_size
        if not viewport:
            return
        # 2-4 случайных движения
        for _ in range(random.randint(2, 4)):
            x = random.randint(100, viewport["width"] - 100)
            y = random.randint(100, viewport["height"] - 100)
            page.mouse.move(x, y, steps=random.randint(5, 15))
            time.sleep(random.uniform(0.1, 0.3))
    except Exception:
        pass


def human_scroll(page):
    """Реалистичный скролл страницы (несколько шагов, разные скорости)."""
    try:
        # Скроллим в 2-4 этапа
        for _ in range(random.randint(2, 4)):
            scroll_amount = random.randint(200, 600)
            page.evaluate(f"window.scrollBy(0, {scroll_amount})")
            time.sleep(random.uniform(0.3, 0.8))
        
        # Иногда скроллим немного вверх (как человек)
        if random.random() < 0.3:
            page.evaluate(f"window.scrollBy(0, -{random.randint(50, 150)})")
            time.sleep(random.uniform(0.2, 0.5))
    except Exception:
        pass


def simulate_reading(page, min_sec=1.5, max_sec=4.0):
    """Имитация чтения страницы: задержка + мышь + скролл."""
    human_delay(min_sec, max_sec)
    human_mouse_move(page)
    human_scroll(page)


def save_cookies(context, filename=None):
    """Сохраняет cookies browser context в JSON файл."""
    filename = filename or COOKIES_FILE
    try:
        cookies = context.cookies()
        with open(filename, "w", encoding="utf-8") as f:
            json.dump(cookies, f, ensure_ascii=False, indent=2)
        logger.debug(f"Cookies сохранены в {filename} ({len(cookies)} шт.)")
    except Exception as e:
        logger.warning(f"Не удалось сохранить cookies: {e}")


def load_cookies(context, filename=None):
    """Загружает cookies из JSON файла в browser context."""
    filename = filename or COOKIES_FILE
    try:
        if os.path.exists(filename):
            with open(filename, "r", encoding="utf-8") as f:
                cookies = json.load(f)
            context.add_cookies(cookies)
            logger.info(f"Загружено {len(cookies)} cookies из {filename}")
            return True
    except Exception as e:
        logger.warning(f"Не удалось загрузить cookies: {e}")
    return False


def get_cookies_dict(context) -> dict:
    """Извлекает cookies из Playwright context в формате dict для httpx.
    Фильтрует только необходимые для API запросов."""
    cookies = context.cookies()
    # Оставляем только cookies домена avito.ru и самые важные
    ESSENTIAL_COOKIE_NAMES = {
        "sessid", "session", "u", "v", "f", "ft", "dfp_group", 
        "sx", "sx2", "luri", "buyer_laas_location",
        "__cf_bm", "cf_clearance", "_cf_bm", "srv_id",
    }
    result = {}
    for c in cookies:
        domain = c.get("domain", "")
        name = c.get("name", "")
        # Только cookies с домена avito.ru
        if "avito.ru" not in domain:
            continue
        # Приоритет: essential cookies, пропускаем гигантские tracking cookies
        if name in ESSENTIAL_COOKIE_NAMES or name.startswith("_"):
            result[name] = c["value"]
        # Ограничиваем общее количество
        if len(result) >= 25:
            break
    return result


def rotate_session(browser, old_context, proxy_url=None):
    """
    Пересоздаёт browser context при бане (новый UA + viewport).
    
    Args:
        browser: Playwright browser object
        old_context: Старый browser context для закрытия
        proxy_url: URL прокси (не используется — proxy задан на уровне browser)
    
    Returns:
        (new_context, new_page)
    """
    try:
        old_context.close()
    except Exception:
        pass
    
    new_context = browser.new_context(
        viewport=random_viewport(),
        locale="ru-RU",
        timezone_id="Europe/Moscow",
        user_agent=random.choice(USER_AGENTS),
    )
    new_page = new_context.new_page()
    _stealth_instance.apply_stealth_sync(new_page)
    logger.info("Session rotated: новый UA + viewport")
    return new_context, new_page
# ===================== END ANTI-DETECT FUNCTIONS =====================


def main():
    global shutdown_requested, intermediate_results, headless_mode
    
    parser = argparse.ArgumentParser(description="Avito Business Scraper")
    parser.add_argument("--price-min", type=int, default=None, help="Минимальная цена")
    parser.add_argument("--search-url", default=None, help="URL поиска Avito")
    parser.add_argument("--output", default=None, help="Файл результатов CSV")
    parser.add_argument("--debug", action="store_true", help="Debug-логирование")
    parser.add_argument("--proxy", default=None, help="URL прокси")
    parser.add_argument("--captcha-key", default=None, help="API-ключ CAPTCHA")
    parser.add_argument("--headful", action="store_true", help="Браузер с окном")
    # Новые аргументы
    parser.add_argument("--only-new", action="store_true", help="Только новые объявления (не в БД)")
    parser.add_argument("--db-file", default=None, help="Путь к SQLite файлу")
    parser.add_argument("--reset-db", action="store_true", help="Очистить БД и начать заново")
    parser.add_argument("--show-stats", action="store_true", help="Показать статистику БД и выйти")
    parser.add_argument("--max-workers", type=int, default=3, help="Кол-во потоков обработки")
    
    args = parser.parse_args()
    
    # Настройка
    log_level = logging.DEBUG if args.debug else logging.INFO
    logging.basicConfig(level=log_level, format="%(message)s", datefmt="[%X]",
                        handlers=[RichHandler(rich_tracebacks=True)])
    
    price_min = args.price_min if args.price_min is not None else PRICE_MIN
    search_url = args.search_url or SEARCH_URL
    output_file = args.output or OUTPUT_CSV
    proxy_url = args.proxy or PROXY_URL
    db_file = args.db_file or DB_FILE
    only_new = args.only_new
    
    if args.headful:
        headless_mode = False
    
    # Инициализация БД
    init_db(db_file)
    
    # --reset-db
    if args.reset_db:
        reset_db(db_file)
        logger.info("БД очищена")
        if not args.show_stats:
            return
    
    # --show-stats
    if args.show_stats:
        db_stats = get_db_stats(db_file)
        console = Console()
        console.print("=" * 50, style="bold")
        console.print("  СТАТИСТИКА БАЗЫ ДАННЫХ", style="bold cyan")
        console.print("=" * 50, style="bold")
        console.print(f"  Всего записей:     {db_stats['total']}")
        console.print(f"  Брокеры:           {db_stats['brokers']}", style="yellow")
        console.print(f"  Владельцы:         {db_stats['owners']}", style="green")
        console.print(f"  Без имени:         {db_stats['no_seller']}", style="dim")
        console.print("=" * 50, style="bold")
        return
    
    # Загрузка брокеров
    brokers_set = load_brokers()
    db_brokers = get_known_brokers_from_db(db_file)
    brokers_set |= db_brokers
    logger.info(f"Загружено {len(brokers_set)} брокеров (config + БД)")
    
    # Установка signal handler
    signal.signal(signal.SIGINT, signal_handler)
    if hasattr(signal, 'SIGTERM'):
        signal.signal(signal.SIGTERM, signal_handler)
    
    # Баннер
    logger.info("=" * 60)
    logger.info("Avito Business Scraper v2 (API mode)")
    logger.info("=" * 60)
    logger.info(f"URL поиска: {search_url}")
    logger.info(f"Минимальная цена: {price_min:,} ₽")
    logger.info(f"Файл результатов: {output_file}")
    logger.info(f"БД: {db_file}")
    logger.info(f"Только новые: {'да' if only_new else 'нет'}")
    logger.info(f"Потоков обработки: {args.max_workers}")
    logger.info("=" * 60)
    
    results = []
    context = None
    browser_obj = None
    
    try:
        with sync_playwright() as p:
            # Запуск браузера
            logger.info("Запуск браузера...")
            launch_opts = {"headless": headless_mode}
            if proxy_url:
                launch_opts["proxy"] = {"server": proxy_url}
            browser_obj = p.chromium.launch(**launch_opts)
            
            context = browser_obj.new_context(
                viewport=random_viewport(),
                locale="ru-RU",
                timezone_id="Europe/Moscow",
                user_agent=random.choice(USER_AGENTS),
            )
            page = context.new_page()
            _stealth_instance.apply_stealth_sync(page)
            
            # Загрузка cookies
            load_cookies(context)
            
            # Загрузка главной страницы для получения cookies сессии
            logger.info("Загрузка Avito для получения cookies...")
            safe_goto(page, "https://www.avito.ru/krasnodar")
            human_delay(2, 4)
            
            # Сохраняем cookies для API запросов
            cookies_dict = get_cookies_dict(context)
            save_cookies(context)
            
            # === ЭТАП 1: Сбор карточек через API (БЕЗ фильтра цены) ===
            logger.info("Сбор карточек через API...")
            raw_listings = collect_listings_api(cookies_dict, search_url, price_min=0)
            
            # Если API не вернул результатов — fallback на Playwright HTML парсинг
            if not raw_listings:
                logger.warning("API не вернул данных, используем HTML-парсинг...")
                raw_listings = collect_listings(page, search_url, price_min=0)
            
            if not raw_listings:
                logger.warning("Карточки не найдены")
                return
            
            logger.info(f"Собрано {len(raw_listings)} карточек")
            
            # === ЭТАП 2: Фильтрация ===
            logger.info("=" * 50)
            logger.info("ЭТАП 2: Фильтрация карточек")
            logger.info("=" * 50)
            
            filtered = []
            skipped_known = 0
            skipped_price = 0
            
            for item in raw_listings:
                title = item.get("title", "")
                seller = item.get("seller_name", "")
                url = item.get("url", "")
                price = item.get("price", 0)
                
                # Фильтр "только новые"
                if only_new:
                    # Проверка по URL
                    if url and is_listing_known(url, db_file):
                        skipped_known += 1
                        logger.debug(f"  Пропуск (URL в БД): {url}")
                        continue
                    
                    # Проверка по title + seller
                    if title and seller:
                        if is_listing_known_by_title_seller(title, seller, db_file):
                            skipped_known += 1
                            logger.debug(f"  Пропуск (title+seller в БД): {title[:40]}")
                            continue
                    elif title:
                        # Только по title если seller нет
                        if is_listing_known_by_title(title, db_file):
                            skipped_known += 1
                            logger.debug(f"  Пропуск (title в БД): {title[:40]}")
                            continue
                
                # Фильтр по цене (если цена известна и > 0)
                if price > 0 and price < price_min:
                    skipped_price += 1
                    logger.debug(f"  Пропуск (цена {price:,} < {price_min:,}): {title[:40]}")
                    continue
                
                filtered.append(item)
            
            logger.info(f"Пропущено: {skipped_known} известных, {skipped_price} дешёвых")
            logger.info(f"К обработке: {len(filtered)} карточек")
            
            # === ЭТАП 3: Обработка карточек (параллельно) ===
            logger.info("=" * 50)
            logger.info(f"ЭТАП 3: Обработка {len(filtered)} карточек")
            logger.info("=" * 50)
            
            results = []
            proc_stats = {"total": 0, "brokers": 0, "owners": 0, "errors": 0, "skipped_price": 0, "no_seller": 0}
            _proc_lock = threading.Lock()
            
            def process_card(item):
                """Полная обработка карточки: API детали → брокер → LLM."""
                try:
                    item_id = item.get("item_id", "")
                    item_url = item.get("url", "")
                    
                    logger.debug(f"[process] Начало: id={item_id} url={item_url[:60]}")
                    
                    # 1. Получить детали через HTML страницу
                    card_data = {}
                    if item_id or item_url:
                        card_data = fetch_item_details_api(item_id, cookies_dict, item_url=item_url)
                        logger.debug(f"[process] HTML ответ: title='{card_data.get('title', '')[:30]}' seller='{card_data.get('seller_name', '')}'")
                    
                    # 2. Заполнить пропуски из этапа 1
                    if not card_data.get("title"):
                        card_data["title"] = item.get("title", "")
                    if not card_data.get("price") or card_data.get("price", 0) == 0:
                        card_data["price"] = item.get("price", 0)
                    if not card_data.get("url"):
                        card_data["url"] = item_url
                    if not card_data.get("item_id"):
                        card_data["item_id"] = item_id
                    
                    seller_name = card_data.get("seller_name", "")
                    title = card_data.get("title", "")
                    price = card_data.get("price", 0)
                    
                    # 3. Повторная фильтрация по цене (если цена стала известна на этом этапе)
                    if price > 0 and price < price_min:
                        card_data["is_broker"] = 0
                        save_listing(card_data, db_file)
                        logger.info(f"  ⏩ Цена {price:,}₽ < {price_min:,}₽: {title[:40]}")
                        return {"status": "skipped_price"}
                    
                    # 4. Проверка брокера
                    if seller_name and is_broker(seller_name, brokers_set):
                        card_data["is_broker"] = 1
                        save_listing(card_data, db_file)
                        logger.info(f"  🏢 Брокер: {seller_name} | {title[:40]} | {price:,}₽")
                        return {"status": "broker"}
                    
                    # 5. Не брокер — LLM анализ
                    if not seller_name:
                        logger.debug(f"  ⚠ Нет seller_name: {title[:40]}")
                    
                    financial = analyze_financials(card_data)
                    card_data.update(financial)
                    card_data["is_broker"] = 0
                    
                    # 6. Сохранить в БД
                    save_listing(card_data, db_file)
                    
                    rev = financial.get("revenue", 0)
                    prof = financial.get("profit", 0)
                    logger.info(f"  ✅ Владелец: {seller_name or '?'} | {title[:35]} | {price:,}₽ | rev={rev:,} prof={prof:,}")
                    
                    return {"status": "owner", "card": card_data}
                    
                except Exception as e:
                    logger.error(f"  ❌ Ошибка: {item.get('title', '?')[:30]}: {e}")
                    return {"status": "error"}
            
            max_workers = args.max_workers
            
            with Progress(
                SpinnerColumn(),
                TextColumn("[bold blue]Обработка карточек"),
                BarColumn(),
                TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
                TextColumn("({task.completed}/{task.total})"),
                TextColumn("| 👤{task.fields[owners]} 🏢{task.fields[brokers]} ❌{task.fields[errors]}"),
                TimeRemainingColumn(),
            ) as progress:
                task_id = progress.add_task("Обработка", total=len(filtered), owners=0, brokers=0, errors=0)
                
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    future_to_item = {executor.submit(process_card, item): item for item in filtered}
                    
                    for future in as_completed(future_to_item):
                        if shutdown_requested:
                            executor.shutdown(wait=False, cancel_futures=True)
                            break
                        
                        try:
                            result = future.result(timeout=180)
                            
                            with _proc_lock:
                                proc_stats["total"] += 1
                                
                                if result["status"] == "owner":
                                    proc_stats["owners"] += 1
                                    results.append(result["card"])
                                    with results_lock:
                                        intermediate_results.append(result["card"])
                                elif result["status"] == "broker":
                                    proc_stats["brokers"] += 1
                                elif result["status"] == "error":
                                    proc_stats["errors"] += 1
                                elif result["status"] == "skipped_price":
                                    proc_stats["skipped_price"] += 1
                        
                        except Exception as e:
                            logger.error(f"  Ошибка future: {e}")
                            with _proc_lock:
                                proc_stats["errors"] += 1
                        
                        progress.update(
                            task_id, advance=1,
                            owners=proc_stats["owners"],
                            brokers=proc_stats["brokers"],
                            errors=proc_stats["errors"]
                        )
            
            # Итог этапа 3
            logger.info("=" * 50)
            logger.info(f"ЭТАП 3 завершён:")
            logger.info(f"  Обработано: {proc_stats['total']}")
            logger.info(f"  Владельцы: {proc_stats['owners']}")
            logger.info(f"  Брокеры: {proc_stats['brokers']}")
            logger.info(f"  Пропущено по цене: {proc_stats['skipped_price']}")
            logger.info(f"  Ошибки: {proc_stats['errors']}")
            logger.info("=" * 50)
            
            # === ЭТАП 4: Вывод результатов ===
            save_cookies(context)
            
            print_final_statistics(results, proc_stats, len(raw_listings))
            
            if results:
                display_results_table(results)
            else:
                logger.warning("Нет результатов для вывода")
            
            save_to_csv(results, output_file)
            
            # Финальное сообщение
            console = Console()
            console.print()
            console.print("РАБОТА ЗАВЕРШЕНА", style="bold green")
            console.print(f"Результаты: [bold]{output_file}[/bold] ({len(results)} записей)")
            console.print(f"БД: [bold]{db_file}[/bold] ({get_db_stats(db_file)['total']} всего)")
            console.print()
    
    except Exception as e:
        logger.error(f"Критическая ошибка: {e}")
        import traceback
        traceback.print_exc()
        if results:
            save_to_csv(results, "emergency_results.csv")
            logger.info("Аварийное сохранение в emergency_results.csv")
    
    finally:
        try:
            if context:
                save_cookies(context)
                context.close()
        except Exception:
            pass
        try:
            if browser_obj:
                browser_obj.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
