import pytest
import xml.etree.ElementTree as ET

from datetime import date
from sqlalchemy.orm import Session

from routers import products
from services.products import SyncProductsResult, ProductsSyncAbortedError
from services.smb import SmbFileNotFoundError, SmbUnavailableError


# Тестирование успешной синхронизации через ручку
def test_syncproducts(client, monkeypatch):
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


# Тестирование ошибок ручки и их HTTP-кодов
@pytest.mark.parametrize("error, status", [(SmbFileNotFoundError, 503),
                                           (SmbUnavailableError, 503),
                                           (ProductsSyncAbortedError, 409),
                                           (ET.ParseError, 500),])
def test_syncproducts_errors(client, monkeypatch, error, status):
    def broken_sync(session: Session, today: date):
        raise error("Ошибка синхронизации файла с деталями")

    monkeypatch.setattr(products, "sync_products_from_file", broken_sync)

    response = client.post("/api/v1/syncproducts")
    assert response.status_code == status
    assert response.json() == {"detail": "Ошибка синхронизации файла с деталями"}