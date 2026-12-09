from datetime import datetime
from sqlalchemy.orm import Session

import pytest

from routers import pricelists

# Уведомления в Telegram в тестах ручек не отправляем, а собираем в список
@pytest.fixture(autouse=True)
def telegram_messages(monkeypatch):
    messages = []
    monkeypatch.setattr(pricelists, "notify_pricelist",
                        lambda header, files, lines: messages.append((header, files, lines)))
    monkeypatch.setattr(pricelists, "notify_pricelist_error",
                        lambda header, files, reason: messages.append((header, files, reason)))
    return messages

# Тестирование успешной генерации прайс-листов Дрома
def test_create_price_list_drom(client, monkeypatch):
    def fake_sync(session: Session, generated_at: datetime):
        return (12, 34)


    monkeypatch.setattr(pricelists, "create_drom_pricelists", fake_sync)

    response = client.post("/api/v1/createpricelistdrom")

    assert response.status_code == 200
    assert response.json() == {"in_stock": 12,
                               "on_request": 34}

# Тестирование ошибки ручки дрома
def test_create_price_list_drom_os_error(client, monkeypatch):
    def broken_drom(session: Session, generated_at: datetime):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_drom_pricelists", broken_drom)

    response = client.post("/api/v1/createpricelistdrom")
    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}

# Тестирование успешной генерации прайс листа ВК
def test_create_price_list_vk(client, monkeypatch):
    def fake_vk(session: Session, generated_at: datetime):
        return 5

    monkeypatch.setattr(pricelists, "create_vk_pricelist", fake_vk)

    response = client.post("/api/v1/createpricelistvk")

    assert response.status_code == 200
    assert response.json() == {"offers": 5}

# Тестирование ошибки ручки ВК
def test_create_price_list_vk_os_error(client, monkeypatch):
    def broken_vk(session: Session, generated_at: datetime):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_vk_pricelist", broken_vk)

    response = client.post("/api/v1/createpricelistvk")

    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}

# Тестирование успешной генерации прайс листа 2ГИС
def test_create_price_list_2gis(client, monkeypatch):
    def fake_2gis(session: Session, generated_at: datetime):
        return 7

    monkeypatch.setattr(pricelists, "create_2gis_pricelist", fake_2gis)

    response = client.post("/api/v1/createpricelist2gis")

    assert response.status_code == 200
    assert response.json() == {"offers": 7}

# Тестирование ошибки ручки 2ГИС
def test_create_price_list_2gis_os_error(client, monkeypatch):
    def broken_2gis(session: Session, generated_at: datetime):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_2gis_pricelist", broken_2gis)

    response = client.post("/api/v1/createpricelist2gis")

    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}

# Тестирование успешной генерации прайс листа Авито
def test_create_price_list_avito(client, monkeypatch, telegram_messages):
    def fake_avito(session: Session):
        return (12300, 340)

    monkeypatch.setattr(pricelists, "create_avito_pricelist", fake_avito)

    response = client.post("/api/v1/createpricelistavito")

    assert response.status_code == 200
    assert response.json() == {"offers": 12300, "to_fix": 340}
    assert telegram_messages == [("Прайс-лист Авито обновлён",
                                  ["avitooutputinstock_new.xml", "avitooutputinstock_tofix_new.xlsx"],
                                  ["Позиций: 12 300", "На исправление: 340 → avitooutputinstock_tofix_new.xlsx"])]

# Тестирование ошибки ручки Авито
def test_create_price_list_avito_os_error(client, monkeypatch, telegram_messages):
    def broken_avito(session: Session):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_avito_pricelist", broken_avito)

    response = client.post("/api/v1/createpricelistavito")

    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}
    assert telegram_messages == [("Прайс-лист Авито НЕ сформирован", ["avitooutputinstock_new.xml"], "нет доступа")]
