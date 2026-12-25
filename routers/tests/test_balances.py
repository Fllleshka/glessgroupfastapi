from datetime import datetime
from decimal import Decimal

import pytest

from routers import balances
from services.avito_api import AvitoApiError
from services.drom_balance import DromBalanceError, DROM_SESSION_EXPIRED
from services.balances import BalanceForecast


# Функция проверки единственной записи о запуске
def assert_balance_run(task_runs, task_name, schedule_time, status, details=None, error_message=None):
    assert len(task_runs) == 1
    run = task_runs[0]
    assert run["task_name"] == task_name
    assert run["schedule_time"] == schedule_time
    assert run["status"] == status
    assert run["details"] == details
    assert run["error_message"] == error_message
    assert datetime.fromisoformat(run["started"]) <= datetime.now()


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


def test_balance_avito(client, monkeypatch, fake, task_runs):
    calls, forecast = fake
    monkeypatch.setattr(balances, "fetch_avito_balance", lambda: Decimal("2900"))

    response = client.post("/api/v1/balanceavito")

    assert response.status_code == 200
    assert response.json() == {"platform": "avito", "amount": 2900, "daily_spend": 1100, "days_left": 2, "status": "low"}
    assert calls["saved"] == [("avito", Decimal("2900"))]
    assert calls["notify"] == [("avito", forecast, [111])]
    assert_balance_run(task_runs, "Проверка баланса Авито", "11:00", "ok", details="Баланс получен")


def test_balance_avito_error(client, monkeypatch, fake, task_runs):
    calls, forecast = fake

    def broken():
        raise AvitoApiError("Авито ответил HTTP 401 на /token/")

    monkeypatch.setattr(balances, "fetch_avito_balance", broken)

    response = client.post("/api/v1/balanceavito")

    assert response.status_code == 502
    assert response.json() == {"detail": "Авито ответил HTTP 401 на /token/"}
    assert calls["saved"] == []
    assert calls["error"] == [("avito", "Авито ответил HTTP 401 на /token/", [111])]
    assert_balance_run(task_runs, "Проверка баланса Авито", "11:00",
                       "error", error_message="Авито ответил HTTP 401 на /token/")


def test_balance_drom(client, monkeypatch, fake, task_runs):
    calls, forecast = fake
    monkeypatch.setattr(balances, "fetch_drom_balance", lambda: Decimal("4422"))

    response = client.post("/api/v1/balancedrom")

    assert response.status_code == 200
    assert response.json()["platform"] == "drom"
    assert calls["saved"] == [("drom", Decimal("4422"))]
    assert calls["notify"] == [("drom", forecast, [111])]
    assert_balance_run(task_runs, "Проверка баланса Дром", "11:05", "ok", details="Баланс получен")


def test_balance_drom_session_expired(client, monkeypatch, fake, task_runs):
    calls, forecast = fake

    def expired():
        raise DromBalanceError(DROM_SESSION_EXPIRED)

    monkeypatch.setattr(balances, "fetch_drom_balance", expired)

    response = client.post("/api/v1/balancedrom")

    assert response.status_code == 502
    assert calls["error"] == [("drom", DROM_SESSION_EXPIRED, [111])]
    assert_balance_run(task_runs, "Проверка баланса Дром", "11:05", "error", error_message=DROM_SESSION_EXPIRED)


def test_balance_yandex_direct(client, monkeypatch, fake, task_runs):
    calls, forecast = fake
    monkeypatch.setattr(balances, "fetch_yandex_direct_balance", lambda: Decimal("15000"))

    response = client.post("/api/v1/balanceyandexdirect")

    assert response.status_code == 200
    assert response.json()["platform"] == "yandex_direct"
    assert calls["saved"] == [("yandex_direct", Decimal("15000"))]
    assert calls["notify"] == [("yandex_direct", forecast, [111])]
    assert_balance_run(task_runs, "Проверка баланса Яндекс Директ", "11:10", "ok", details="Баланс получен")


# Сбой после получения баланса (история, прогноз) тоже записывается на дашборд
def test_balance_unexpected_error(client, monkeypatch, fake, task_runs):
    def broken_save(session, platform, amount, now):
        raise RuntimeError("boom")

    monkeypatch.setattr(balances, "fetch_avito_balance", lambda: Decimal("2900"))
    monkeypatch.setattr(balances, "save_and_forecast", broken_save)

    with pytest.raises(RuntimeError, match="boom"):
        client.post("/api/v1/balanceavito")

    assert_balance_run(task_runs, "Проверка баланса Авито", "11:00", "error", error_message="RuntimeError: boom")
