import pytest
import xml.etree.ElementTree as ET

from datetime import date
from sqlalchemy.orm import Session

from routers import products
from services.products import SyncProductsResult, ProductsSyncAbortedError
from services.smb import SmbFileNotFoundError, SmbUnavailableError


# Уведомления в Telegram в тестах ручки не отправляем, а собираем в список
@pytest.fixture(autouse=True)
def telegram_messages(monkeypatch):
    messages = []
    monkeypatch.setattr(products, "notify_products",
                        lambda created, updated, unchanged, lost: messages.append((created, updated, unchanged, lost)))
    monkeypatch.setattr(products, "notify_products_error",
                        lambda header, reason, icon="❌": messages.append((header, reason, icon)))
    return messages


# Тестирование успешной синхронизации через ручку
def test_syncproducts(client, monkeypatch, telegram_messages):
    def fake_sync(session: Session, today: date):
        return SyncProductsResult(
            created=1,
            updated=2,
            unchanged=3,
            lost=4)


    monkeypatch.setattr(products, "sync_products_from_file", fake_sync)

    response = client.post("/api/v1/syncproducts")

    assert response.status_code == 200
    assert response.json() == {"created": 1,
                               "updated": 2,
                               "unchanged": 3,
                               "lost": 4}
    assert telegram_messages == [(1, 2, 3, 4)]


# Тестирование ошибок ручки и их HTTP-кодов
@pytest.mark.parametrize("error, status, header, icon",
                         [(SmbFileNotFoundError, 503, "1С: файл выгрузки недоступен", "❌"),
                          (SmbUnavailableError, 503, "1С: файл выгрузки недоступен", "❌"),
                          (ProductsSyncAbortedError, 409, "1С: синхронизация отменена", "⚠️"),
                          (ET.ParseError, 500, "1С: ошибка в файле выгрузки", "❌")])
def test_syncproducts_errors(client, monkeypatch, telegram_messages, error, status, header, icon):
    def broken_sync(session: Session, today: date):
        raise error("Ошибка синхронизации файла с деталями")

    monkeypatch.setattr(products, "sync_products_from_file", broken_sync)

    response = client.post("/api/v1/syncproducts")
    assert response.status_code == status
    assert response.json() == {"detail": "Ошибка синхронизации файла с деталями"}
    assert telegram_messages == [(header, "Ошибка синхронизации файла с деталями", icon)]