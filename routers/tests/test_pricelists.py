from datetime import datetime
from sqlalchemy.orm import Session

import pytest

from routers import pricelists
from services.freshness import FileCheck

# Уведомления в Telegram в тестах ручек не отправляем, а собираем в список
@pytest.fixture(autouse=True)
def telegram_messages(monkeypatch):
    messages = []
    monkeypatch.setattr(pricelists, "notify_pricelist",
                        lambda header, files, lines: messages.append((header, files, lines)))
    monkeypatch.setattr(pricelists, "notify_pricelist_error",
                        lambda header, files, reason: messages.append((header, files, reason)))
    return messages

# Записи в базу дашборда в тестах ручек не делаем, а собираем аргументы вызовов в список
@pytest.fixture(autouse=True)
def task_runs(monkeypatch):
    runs = []
    monkeypatch.setattr(pricelists, "log_task_run", lambda **kwargs: runs.append(kwargs))
    return runs

# Тестирование успешной генерации прайс-листов Дрома
def test_create_price_list_drom(client, monkeypatch, task_runs):
    def fake_sync(session: Session, generated_at: datetime):
        return (12, 34)


    monkeypatch.setattr(pricelists, "create_drom_pricelists", fake_sync)

    response = client.post("/api/v1/createpricelistdrom")

    assert response.status_code == 200
    assert response.json() == {"in_stock": 12,
                               "on_request": 34}
    assert len(task_runs) == 1
    assert task_runs[0]["task_name"] == "Обновление прайс-листа Дром"
    assert task_runs[0]["status"] == "ok"
    assert task_runs[0]["details"] == "В наличии: 12 | Под заказ: 34"

# Тестирование ошибки ручки дрома
def test_create_price_list_drom_os_error(client, monkeypatch, task_runs):
    def broken_drom(session: Session, generated_at: datetime):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_drom_pricelists", broken_drom)

    response = client.post("/api/v1/createpricelistdrom")
    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}
    assert len(task_runs) == 1
    assert task_runs[0]["task_name"] == "Обновление прайс-листа Дром"
    assert task_runs[0]["status"] == "error"
    assert task_runs[0]["error_message"] == "нет доступа"

# Тестирование успешной генерации прайс листа ВК
def test_create_price_list_vk(client, monkeypatch, task_runs):
    def fake_vk(session: Session, generated_at: datetime):
        return 5

    monkeypatch.setattr(pricelists, "create_vk_pricelist", fake_vk)

    response = client.post("/api/v1/createpricelistvk")

    assert response.status_code == 200
    assert response.json() == {"offers": 5}
    assert len(task_runs) == 1
    assert task_runs[0]["task_name"] == "Обновление прайс-листа ВК"
    assert task_runs[0]["schedule_time"] == "01:20"
    assert task_runs[0]["status"] == "ok"
    assert task_runs[0]["details"] == "Позиций: 5"

# Тестирование ошибки ручки ВК
def test_create_price_list_vk_os_error(client, monkeypatch, task_runs):
    def broken_vk(session: Session, generated_at: datetime):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_vk_pricelist", broken_vk)

    response = client.post("/api/v1/createpricelistvk")

    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}
    assert len(task_runs) == 1
    assert task_runs[0]["task_name"] == "Обновление прайс-листа ВК"
    assert task_runs[0]["schedule_time"] == "01:20"
    assert task_runs[0]["status"] == "error"
    assert task_runs[0]["error_message"] == "нет доступа"

# Тестирование успешной генерации прайс листа 2ГИС
def test_create_price_list_2gis(client, monkeypatch, task_runs):
    def fake_2gis(session: Session, generated_at: datetime):
        return 7

    monkeypatch.setattr(pricelists, "create_2gis_pricelist", fake_2gis)

    response = client.post("/api/v1/createpricelist2gis")

    assert response.status_code == 200
    assert response.json() == {"offers": 7}
    assert len(task_runs) == 1
    assert task_runs[0]["task_name"] == "Обновление прайс-листа 2ГИС"
    assert task_runs[0]["schedule_time"] == "01:30"
    assert task_runs[0]["status"] == "ok"
    assert task_runs[0]["details"] == "Позиций: 7"

# Тестирование ошибки ручки 2ГИС
def test_create_price_list_2gis_os_error(client, monkeypatch, task_runs):
    def broken_2gis(session: Session, generated_at: datetime):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_2gis_pricelist", broken_2gis)

    response = client.post("/api/v1/createpricelist2gis")

    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}
    assert len(task_runs) == 1
    assert task_runs[0]["task_name"] == "Обновление прайс-листа 2ГИС"
    assert task_runs[0]["schedule_time"] == "01:30"
    assert task_runs[0]["status"] == "error"
    assert task_runs[0]["error_message"] == "нет доступа"

# Тестирование успешной генерации прайс листа Авито
def test_create_price_list_avito(client, monkeypatch, telegram_messages, task_runs):
    def fake_avito(session: Session):
        return (12300, 340)

    monkeypatch.setattr(pricelists, "create_avito_pricelist", fake_avito)

    response = client.post("/api/v1/createpricelistavito")

    assert response.status_code == 200
    assert response.json() == {"offers": 12300, "to_fix": 340}
    assert telegram_messages == [("Прайс-лист Авито обновлён",
                                  ["avitooutputinstock.xml", "avitooutputinstock_tofix.xlsx"],
                                  ["Позиций: 12 300", "На исправление: 340 → avitooutputinstock_tofix.xlsx"])]
    assert len(task_runs) == 1
    assert task_runs[0]["task_name"] == "Обновление прайс-листа Авито"
    assert task_runs[0]["schedule_time"] == "01:10"
    assert task_runs[0]["status"] == "ok"
    assert task_runs[0]["details"] == "Позиций: 12300 | На исправление: 340"

# Тестирование ошибки ручки Авито
def test_create_price_list_avito_os_error(client, monkeypatch, telegram_messages, task_runs):
    def broken_avito(session: Session):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_avito_pricelist", broken_avito)

    response = client.post("/api/v1/createpricelistavito")

    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}
    assert telegram_messages == [("Прайс-лист Авито НЕ сформирован", ["avitooutputinstock.xml"], "нет доступа")]
    assert len(task_runs) == 1
    assert task_runs[0]["task_name"] == "Обновление прайс-листа Авито"
    assert task_runs[0]["schedule_time"] == "01:10"
    assert task_runs[0]["status"] == "error"
    assert task_runs[0]["error_message"] == "нет доступа"


# Ночная проверка: карточка только если что-то не обновилось
def test_check_pricelists(client, monkeypatch):
    now = datetime.now()
    checks = [FileCheck("Выгрузка 1С (tovar_out_new.xml)", modified=now),
              FileCheck("vkontakte.xml", missing=True)]
    sent = []
    monkeypatch.setattr(pricelists, "check_files", lambda: checks)
    monkeypatch.setattr(pricelists, "notify_freshness", lambda stale, total, moment: sent.append((stale, total)))

    response = client.post("/api/v1/checkpricelists")

    assert response.status_code == 200
    body = response.json()
    assert (body["checked"], body["stale"]) == (2, 1)
    assert body["files"][1] == {"file": "vkontakte.xml", "modified": None, "fresh": False, "error": "файла нет"}
    assert sent == [([checks[1]], 2)]


def test_check_pricelists_all_fresh(client, monkeypatch):
    sent = []
    monkeypatch.setattr(pricelists, "check_files", lambda: [FileCheck("vkontakte.xml", modified=datetime.now())])
    monkeypatch.setattr(pricelists, "notify_freshness", lambda stale, total, moment: sent.append(stale))

    response = client.post("/api/v1/checkpricelists")

    assert response.json()["stale"] == 0
    assert sent == []
