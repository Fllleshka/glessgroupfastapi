from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from database.models import BalanceHistory, Users
from services import balances
from services.balances import balance_forecast, save_and_forecast, balance_recipients, BalanceForecast

NOW = datetime(2026, 12, 10, 11, 0)


def day(n: int) -> datetime:
    return NOW - timedelta(days=n)


# Прогноз по истории
@pytest.mark.parametrize("history, amount, expected", [
    # Истории нет — прогноза нет
    ([], Decimal("18300"), BalanceForecast(Decimal("18300"), None, None, None, "unknown")),
    # Пример из обсуждения: 10 000 → 8 500 → пополнение 20 000 → 18 300; расход 3 200 за 3 дня
    ([(day(3), Decimal("10000")), (day(2), Decimal("8500")), (day(1), Decimal("20000"))], Decimal("18300"),
     BalanceForecast(Decimal("18300"), Decimal("1067"), 17, Decimal("-1700"), "ok")),
    # Денег на 3 дня и меньше — пора пополнять
    ([(day(1), Decimal("4000"))], Decimal("2900"),
     BalanceForecast(Decimal("2900"), Decimal("1100"), 2, Decimal("-1100"), "low")),
    # Расхода нет — всё в порядке, срок не считается
    ([(day(2), Decimal("5000"))], Decimal("5000"),
     BalanceForecast(Decimal("5000"), Decimal("0"), None, Decimal("0"), "ok")),
    # Проверки слишком близко по времени — прогноза ещё нет, но изменение есть
    ([(NOW - timedelta(hours=2), Decimal("5100"))], Decimal("5000"),
     BalanceForecast(Decimal("5000"), None, None, Decimal("-100"), "unknown")),
    # Проверки старше 7 дней в расход не идут
    ([(day(30), Decimal("90000")), (day(1), Decimal("6000"))], Decimal("5000"),
     BalanceForecast(Decimal("5000"), Decimal("1000"), 5, Decimal("-1000"), "ok")),
])
def test_balance_forecast(history, amount, expected):
    assert balance_forecast(history, amount, NOW) == expected


# Сохранение проверки и прогноз по базе
def test_save_and_forecast(balances_session):
    balances_session.add_all([BalanceHistory(platform="avito", checked_at=day(1), amount=Decimal("4000")),
                              BalanceHistory(platform="drom", checked_at=day(1), amount=Decimal("100"))])
    balances_session.commit()

    forecast = save_and_forecast(balances_session, "avito", Decimal("2900"), NOW)

    assert forecast == BalanceForecast(Decimal("2900"), Decimal("1100"), 2, Decimal("-1100"), "low")
    rows = balances_session.query(BalanceHistory).filter_by(platform="avito").order_by(BalanceHistory.checked_at).all()
    assert [(row.checked_at, Decimal(row.amount)) for row in rows] == [(day(1), Decimal("4000")), (NOW, Decimal("2900"))]


# Получатели балансов — по ключам сотрудников
def test_balance_recipients(users_session, monkeypatch):
    def user(key, telegramid):
        return Users(key=key, firstname="И", secondname="Ф", patronymic="О", shortname="Ф И.О.",
                     fullname="Ф И О", telegramid=telegramid)

    users_session.add_all([user("OWNER", 111), user("MANAGER", 222), user("NOTG", None)])
    users_session.commit()

    monkeypatch.setattr(balances, "BALANCE_USER_KEYS", ())
    assert balance_recipients(users_session) == []
    monkeypatch.setattr(balances, "BALANCE_USER_KEYS", ("OWNER", "NOTG"))
    assert balance_recipients(users_session) == [111]
