from datetime import date, datetime
from types import SimpleNamespace

import pytest

from services import notifications
from services.notifications import format_count, pricelist_message, error_message, products_message, callcenter_message
from services.notifications import balance_message, days_word, notify_balance
from services.balances import BalanceForecast
from decimal import Decimal
from services.notifications import notify_pricelist, notify_products, notify_products_error
from services.notifications import freshness_message, login_locked_message
from services.freshness import FileCheck

MOMENT = datetime(2026, 12, 9, 17, 43)


# Разряды числа
@pytest.mark.parametrize("value, expected", [(0, "0"), (843, "843"), (12383, "12 383"), (1234567, "1 234 567")])
def test_format_count(value: int, expected: str):
    assert format_count(value) == expected


# Прайс-лист со ссылкой на файл
def test_pricelist_message():
    text = pricelist_message("Прайс-лист 2ГИС обновлён", ["2gisoutputinstock.yml"], ["Позиций: 12 383"],
                             "https://gless.group/files/", MOMENT)

    assert text == ("✅ Прайс-лист 2ГИС обновлён\n"
                    "Файл: 2gisoutputinstock.yml\n"
                    "Позиций: 12 383\n"
                    "https://gless.group/files/2gisoutputinstock.yml\n"
                    "09.12.2026 17:43")


# Несколько файлов и адрес без слэша в конце; без адреса — без ссылок
def test_pricelist_message_two_files():
    files = ["dromoutputinstock.xml", "dromoutputonrequest.xml"]

    with_url = pricelist_message("Прайс-листы Дрома обновлены", files, ["В наличии: 10"], "https://gless.group/files", MOMENT)
    without_url = pricelist_message("Прайс-листы Дрома обновлены", files, ["В наличии: 10"], None, MOMENT)

    assert with_url.splitlines()[1] == "Файлы: dromoutputinstock.xml, dromoutputonrequest.xml"
    assert with_url.splitlines()[3:5] == ["https://gless.group/files/dromoutputinstock.xml",
                                          "https://gless.group/files/dromoutputonrequest.xml"]
    assert "https://" not in without_url


# Ошибка
def test_error_message():
    text = error_message("1С: синхронизация отменена", ["tovar_out.xml"], "мало деталей", MOMENT, icon="⚠️")

    assert text == ("⚠️ 1С: синхронизация отменена\n"
                    "Файл: tovar_out.xml\n"
                    "Причина: мало деталей\n"
                    "09.12.2026 17:43")


# Выгрузка 1С
def test_products_message():
    text = products_message("tovar_out.xml", 12, 340, 38800, 5, MOMENT)

    assert text == ("✅ Выгрузка 1С загружена в базу\n"
                    "Файл: tovar_out.xml\n"
                    "Создано: 12 · Изменено: 340 · Без изменений: 38 800 · Пропало: 5\n"
                    "09.12.2026 17:43")


# Подменяем настройки и отправку
@pytest.fixture
def sent(monkeypatch):
    messages = []
    settings = SimpleNamespace(pricelists_url="https://gless.group/files/",
                               products_file=r"\\SERVER\Обмен\tovar_out.xml")
    monkeypatch.setattr(notifications, "get_settings", lambda: settings)
    monkeypatch.setattr(notifications, "send_telegram", messages.append)
    return messages


# notify_* собирают текст из настроек и отправляют
def test_notify_pricelist(sent):
    notify_pricelist("Прайс-лист ВК обновлён", ["vkontakte.xml"], ["Позиций: 10"])

    assert sent[0].splitlines()[:4] == ["✅ Прайс-лист ВК обновлён", "Файл: vkontakte.xml", "Позиций: 10",
                                        "https://gless.group/files/vkontakte.xml"]


def test_notify_products(sent):
    notify_products(1, 2, 3, 4)
    notify_products_error("1С: файл выгрузки недоступен", "нет доступа")

    assert sent[0].splitlines()[1] == "Файл: tovar_out.xml"
    assert sent[1].splitlines()[:3] == ["❌ 1С: файл выгрузки недоступен", "Файл: tovar_out.xml", "Причина: нет доступа"]


# Если настройки не читаются, уведомление пропускается без исключения
def test_notify_settings_error(monkeypatch):
    messages = []

    def broken_settings():
        raise RuntimeError("нет .env")

    monkeypatch.setattr(notifications, "get_settings", broken_settings)
    monkeypatch.setattr(notifications, "send_telegram", messages.append)

    notify_products(1, 2, 3, 4)

    assert messages == []


def manager(name, shortnumber, status, ok=True):
    return SimpleNamespace(name=name, shortnumber=shortnumber, status=status, ok=ok)


# Call-центр: строка на менеджера, итог
def test_callcenter_message():
    results = [manager("Иванов", 201, "ONLINE"), manager("Сидоров", 202, "OFFLINE"), manager("Петров", 203, "ONLINE")]

    text = callcenter_message(date(2026, 12, 10), results, ["Смирнов"], MOMENT)

    assert text == ("✅ Call-центр на 10.12.2026\n"
                    "🟢 Иванов (201) — включён\n"
                    "⚪ Сидоров (202) — выключен\n"
                    "🟢 Петров (203) — включён\n"
                    "❔ Смирнов — нет в графике\n"
                    "Включено: 2 · Выключено: 1 · Нет в графике: 1\n"
                    "09.12.2026 17:43")


# Call-центр: Beeline не принял статус
def test_callcenter_message_errors():
    results = [manager("Иванов", 201, "ONLINE"), manager("Козлов", 204, "ONLINE", ok=False)]

    lines = callcenter_message(date(2026, 12, 10), results, [], MOMENT).splitlines()

    assert lines[0] == "⚠️ Call-центр на 10.12.2026: есть ошибки"
    assert lines[2] == "❌ Козлов (204) — не удалось включить"
    assert lines[3] == "Включено: 1 · Выключено: 0 · Нет в графике: 0 · Ошибок: 1"



@pytest.mark.parametrize("count, word", [(1, "день"), (2, "дня"), (4, "дня"), (5, "дней"), (11, "дней"),
                                         (12, "дней"), (21, "день"), (22, "дня"), (17, "дней")])
def test_days_word(count, word):
    assert days_word(count) == word


# Баланс: пора пополнить
def test_balance_message_low():
    forecast = BalanceForecast(Decimal("2900"), Decimal("1067"), 2, Decimal("-1400"), "low")

    assert balance_message("avito", forecast, MOMENT) == ("🔴 Авито: пора пополнить аванс\n"
                                                          "Баланс: 2 900 ₽\n"
                                                          "Хватит на: ~2 дня\n"
                                                          "Средний расход: 1 067 ₽/день (за 7 дней)\n"
                                                          "За сутки: −1 400 ₽\n"
                                                          "09.12.2026 17:43")


# Баланс: в порядке, после пополнения; прогноза ещё нет
def test_balance_message_ok_and_unknown():
    ok = BalanceForecast(Decimal("18300"), Decimal("1067"), 17, Decimal("15000"), "ok")
    unknown = BalanceForecast(Decimal("18300"), None, None, None, "unknown")

    assert balance_message("avito", ok, MOMENT).splitlines()[:2] == ["🟢 Авито: баланс в порядке", "Баланс: 18 300 ₽"]
    assert "За сутки: +15 000 ₽" in balance_message("avito", ok, MOMENT)
    assert balance_message("avito", unknown, MOMENT).splitlines() == ["⚪ Авито: прогноз появится позже",
                                                                       "Баланс: 18 300 ₽", "09.12.2026 17:43"]


# Баланс уходит администратору и дополнительным получателям
def test_notify_balance(monkeypatch):
    sent = []
    monkeypatch.setattr(notifications, "send_telegram", lambda text, chat_id=None: sent.append(chat_id))

    notify_balance("avito", BalanceForecast(Decimal("100"), None, None, None, "unknown"), [111, 222])

    assert sent == [None, 111, 222]


# ---------- Ночная проверка файлов ----------

def test_freshness_message():
    moment = datetime(2026, 12, 12, 2, 0)
    stale = [FileCheck("Выгрузка 1С (tovar_out_new.xml)", modified=datetime(2026, 12, 10, 22, 15)),
             FileCheck("dromoutputinstock.xml", modified=datetime(2026, 12, 11, 1, 0)),
             FileCheck("vkontakte.xml", missing=True)]

    assert freshness_message(stale, 7, moment) == ("⚠️ Ночная проверка: файлы не обновились\n"
                                                   "• Выгрузка 1С (tovar_out_new.xml) — изменён 10.12.2026 22:15 (27 ч назад)\n"
                                                   "• dromoutputinstock.xml — изменён 11.12.2026 01:00 (25 ч назад)\n"
                                                   "• vkontakte.xml — файла нет\n"
                                                   "Не обновилось: 3 из 7\n"
                                                   "12.12.2026 02:00")


def test_freshness_message_unavailable():
    moment = datetime(2026, 12, 12, 2, 0)
    stale = [FileCheck("Выгрузка 1С (tovar_out_new.xml)", error="Сетевой диск недоступен"),
             FileCheck("vkontakte.xml", error="Отказано в доступе")]

    assert freshness_message(stale, 7, moment) == ("⚠️ Ночная проверка: файлы не обновились\n"
                                                   "• Выгрузка 1С (tovar_out_new.xml) — недоступна: Сетевой диск недоступен\n"
                                                   "• vkontakte.xml — недоступен: Отказано в доступе\n"
                                                   "Не обновилось: 2 из 7\n"
                                                   "12.12.2026 02:00")


# ---------- Вход на дашборд ----------

def test_login_locked_message():
    assert login_locked_message("director", MOMENT) == ("🔒 Дашборд: вход заблокирован\n"
                                                        "Логин: director\n"
                                                        "Слишком много неверных паролей подряд, блокировка на 15 минут.\n"
                                                        "09.12.2026 17:43")
