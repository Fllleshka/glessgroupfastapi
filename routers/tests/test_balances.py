from decimal import Decimal

import pytest

from routers import balances
from services.avito_api import AvitoApiError
from services.drom_balance import DromBalanceError, DROM_SESSION_EXPIRED
from services.balances import BalanceForecast


# Подменяем всё внешнее: API, базу истории, получателей и уведомления
@pytest.fixture
def fake(monkeypatch):
    calls = {"notify": [], "error": [], "saved": []}
    forecast = BalanceForecast(Decimal("2900"), Decimal("1100"), 2, Decimal("-1100"), "low")

    def fake_save(session, platform, amount, now):
        calls["saved"].append((platform, amount))
        return forecast

    monkeypatch.setattr(balances, "balance_recipients", lambda session: [111])
    monkeypatch.setattr(balances, "save_and_forecast", fake_save)
    monkeypatch.setattr(balances, "notify_balance", lambda platform, f, recipients: calls["notify"].append((platform, f, recipients)))
    monkeypatch.setattr(balances, "notify_balance_error", lambda platform, reason, recipients: calls["error"].append((platform, reason, recipients)))
    return calls, forecast


def test_balance_avito(client, monkeypatch, fake):
    calls, forecast = fake
    monkeypatch.setattr(balances, "fetch_avito_balance", lambda: Decimal("2900"))

    response = client.post("/api/v1/balanceavito")

    assert response.status_code == 200
    assert response.json() == {"platform": "avito", "amount": 2900, "daily_spend": 1100, "days_left": 2, "status": "low"}
    assert calls["saved"] == [("avito", Decimal("2900"))]
    assert calls["notify"] == [("avito", forecast, [111])]


def test_balance_avito_error(client, monkeypatch, fake):
    calls, forecast = fake

    def broken():
        raise AvitoApiError("Авито ответил HTTP 401 на /token/")

    monkeypatch.setattr(balances, "fetch_avito_balance", broken)

    response = client.post("/api/v1/balanceavito")

    assert response.status_code == 502
    assert response.json() == {"detail": "Авито ответил HTTP 401 на /token/"}
    assert calls["saved"] == []
    assert calls["error"] == [("avito", "Авито ответил HTTP 401 на /token/", [111])]


def test_balance_drom(client, monkeypatch, fake):
    calls, forecast = fake
    monkeypatch.setattr(balances, "fetch_drom_balance", lambda: Decimal("4422"))

    response = client.post("/api/v1/balancedrom")

    assert response.status_code == 200
    assert response.json()["platform"] == "drom"
    assert calls["saved"] == [("drom", Decimal("4422"))]
    assert calls["notify"] == [("drom", forecast, [111])]


def test_balance_drom_session_expired(client, monkeypatch, fake):
    calls, forecast = fake

    def expired():
        raise DromBalanceError(DROM_SESSION_EXPIRED)

    monkeypatch.setattr(balances, "fetch_drom_balance", expired)

    response = client.post("/api/v1/balancedrom")

    assert response.status_code == 502
    assert calls["error"] == [("drom", DROM_SESSION_EXPIRED, [111])]


def test_balance_yandex_direct(client, monkeypatch, fake):
    calls, forecast = fake
    monkeypatch.setattr(balances, "fetch_yandex_direct_balance", lambda: Decimal("15000"))

    response = client.post("/api/v1/balanceyandexdirect")

    assert response.status_code == 200
    assert response.json()["platform"] == "yandex_direct"
    assert calls["saved"] == [("yandex_direct", Decimal("15000"))]
    assert calls["notify"] == [("yandex_direct", forecast, [111])]
