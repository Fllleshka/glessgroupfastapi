from datetime import datetime
from sqlalchemy.orm import Session

from routers import pricelists

# Тестирование успешной генерации прайс-листов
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
    def broken_sync(session: Session, generated_at: datetime):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_drom_pricelists", broken_sync)

    response = client.post("/api/v1/createpricelistdrom")
    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}

# Тестирование успешной генерации прайс листа
def test_create_price_list_vk(client, monkeypatch):
    def fake_vk(session: Session, generated_at: datetime):
        return 5

    monkeypatch.setattr(pricelists, "create_vk_pricelist", fake_vk)

    response = client.post("/api/v1/createpricelistvk")

    assert response.status_code == 200
    assert response.json() == {"offers": 5}

# Тестирование ошибки ручки ВК
def test_create_price_list_vk_os_error(client, monkeypatch):
    def broken_sync(session: Session, generated_at: datetime):
        raise PermissionError("нет доступа")

    monkeypatch.setattr(pricelists, "create_vk_pricelist", broken_sync)

    response = client.post("/api/v1/createpricelistvk")

    assert response.status_code == 500
    assert response.json() == {"detail": "нет доступа"}