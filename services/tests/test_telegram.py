from types import SimpleNamespace

import pytest
import requests
from pydantic import SecretStr

from services import telegram
from services.telegram import send_telegram, TELEGRAM_API_URL, TELEGRAM_TIMEOUT

TOKEN = "123:SECRET"


# Подменяем настройки и requests.post, запросы складываем в список
@pytest.fixture
def fake_telegram(monkeypatch):
    calls = []
    state = {"proxy": "socks5h://127.0.0.1:7890", "status": 200, "error": None}

    def fake_settings():
        return SimpleNamespace(telegram_bot_key=SecretStr(TOKEN),
                               admin_telegram_id=42,
                               telegram_proxy=state["proxy"])

    def fake_post(url, json, proxies, timeout):
        calls.append({"url": url, "json": json, "proxies": proxies, "timeout": timeout})
        if state["error"] is not None:
            raise state["error"]
        return SimpleNamespace(ok=state["status"] < 400, status_code=state["status"])

    monkeypatch.setattr(telegram, "get_settings", fake_settings)
    monkeypatch.setattr(telegram.requests, "post", fake_post)
    return calls, state


# Успешная отправка через прокси
def test_send_telegram(fake_telegram):
    calls, state = fake_telegram

    assert send_telegram("Авито: 10 позиций") is True
    assert calls == [{"url": f"{TELEGRAM_API_URL}/bot{TOKEN}/sendMessage",
                      "json": {"chat_id": 42, "text": "Авито: 10 позиций"},
                      "proxies": {"http": "socks5h://127.0.0.1:7890", "https": "socks5h://127.0.0.1:7890"},
                      "timeout": TELEGRAM_TIMEOUT}]


# Без прокси в настройках запрос идёт напрямую
def test_send_telegram_without_proxy(fake_telegram):
    calls, state = fake_telegram
    state["proxy"] = None

    assert send_telegram("текст") is True
    assert calls[0]["proxies"] is None


# Сетевая ошибка: False, без исключения и без токена в логе
def test_send_telegram_network_error(fake_telegram, caplog):
    calls, state = fake_telegram
    state["error"] = requests.ConnectionError(f"Max retries exceeded with url: /bot{TOKEN}/sendMessage")

    assert send_telegram("текст") is False
    assert "ConnectionError" in caplog.text
    assert TOKEN not in caplog.text


# Telegram ответил ошибкой (например, получатель не нажал Start)
def test_send_telegram_http_error(fake_telegram, caplog):
    calls, state = fake_telegram
    state["status"] = 403

    assert send_telegram("текст") is False
    assert "HTTP 403" in caplog.text
