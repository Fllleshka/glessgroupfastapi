from datetime import date, datetime
from types import SimpleNamespace

import pytest

from services import notifications
from services.notifications import format_count, pricelist_message, error_message, products_message, callcenter_message
from services.notifications import notify_pricelist, notify_products, notify_products_error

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
    files = ["dromoutputinstock_new.xml", "dromoutputonrequest_new.xml"]

    with_url = pricelist_message("Прайс-листы Дрома обновлены", files, ["В наличии: 10"], "https://gless.group/files", MOMENT)
    without_url = pricelist_message("Прайс-листы Дрома обновлены", files, ["В наличии: 10"], None, MOMENT)

    assert with_url.splitlines()[1] == "Файлы: dromoutputinstock_new.xml, dromoutputonrequest_new.xml"
    assert with_url.splitlines()[3:5] == ["https://gless.group/files/dromoutputinstock_new.xml",
                                          "https://gless.group/files/dromoutputonrequest_new.xml"]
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
