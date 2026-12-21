from datetime import date
from types import SimpleNamespace

import pytest

import config
from services import epc_photos, pricelists
from services.epc_photos import create_epc_photos, EpcCatalogError, EpcPhotosReport
from services.tests.factories import make_product as base_product


# Позиция с датой последнего появления (колонка обязательная)
def make_product(overrides: dict) -> object:
    return base_product({"last_seen_at": date(2026, 12, 20), **overrides})


# Настройки с реальными папками во временной папке
def set_settings(monkeypatch, tmp_path, epc_folder: str | None):
    settings = SimpleNamespace(epc_folder=epc_folder, photos_folder=str(tmp_path / "photos"),
                               photos_url="https://test/photos/")
    monkeypatch.setattr(config, "get_settings", lambda: settings)
    return settings


def test_create_epc_photos_targets(products_session, tmp_path, monkeypatch):
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    set_settings(monkeypatch, tmp_path, str(catalog))
    products_session.add_all([
        make_product({"id_in_1c": 1, "name": "Ступица", "number": "own photo 1"}),
        make_product({"id_in_1c": 2, "name": "Ступица", "number": "bp4k-33-040", "availability": "Под Заказ"}),
        make_product({"id_in_1c": 3, "name": "Ступица", "number": None}),
        make_product({"id_in_1c": 4, "name": "Услуга: замена", "number": "AAA111"}),
        make_product({"id_in_1c": 5, "name": "Ступица", "number": "ZZZ999", "lost": True}),
        make_product({"id_in_1c": 6, "name": "Ступица", "number": " - "}),
    ])
    products_session.commit()
    monkeypatch.setattr(pricelists, "build_photo_index", lambda folder, url: {1: ["https://test/photos/1/1.jpg"]})
    calls = []

    def fake_make(targets, folder, catalog_root):
        calls.append((targets, folder, catalog_root))
        return EpcPhotosReport(created=1)

    monkeypatch.setattr(epc_photos, "make_epc_photos", fake_make)

    report = create_epc_photos(products_session)

    assert report.created == 1
    assert calls == [({2: "BP4K33040"}, tmp_path / "photos" / "epc", catalog)]


def test_create_epc_photos_no_setting(products_session, tmp_path, monkeypatch):
    set_settings(monkeypatch, tmp_path, None)

    with pytest.raises(EpcCatalogError, match="EPCFOLDER"):
        create_epc_photos(products_session)


def test_create_epc_photos_no_folder(products_session, tmp_path, monkeypatch):
    missing = tmp_path / "нет"
    set_settings(monkeypatch, tmp_path, str(missing))

    with pytest.raises(EpcCatalogError) as error:
        create_epc_photos(products_session)

    assert str(error.value) == f"Нет папки каталога {missing}"


# Новые позиции (меньше 7 дней в выгрузке) ждут своего фото и в цели не попадают
def test_create_epc_photos_waiting(products_session, tmp_path, monkeypatch):
    catalog = tmp_path / "catalog"
    catalog.mkdir()
    set_settings(monkeypatch, tmp_path, str(catalog))
    today = date(2026, 12, 21)
    products_session.add_all([
        make_product({"id_in_1c": 1, "number": "AAA111", "first_seen_at": today}),
        make_product({"id_in_1c": 2, "number": "BBB222", "first_seen_at": date(2026, 12, 15)}),
        make_product({"id_in_1c": 3, "number": "CCC333", "first_seen_at": date(2026, 12, 14)}),
        make_product({"id_in_1c": 4, "number": "DDD444", "first_seen_at": None}),
        make_product({"id_in_1c": 5, "name": "Услуга: замена", "number": "EEE555", "first_seen_at": today}),
    ])
    products_session.commit()
    monkeypatch.setattr(pricelists, "build_photo_index", lambda folder, url: {})
    calls = []

    def fake_make(targets, folder, catalog_root):
        calls.append(targets)
        return EpcPhotosReport()

    monkeypatch.setattr(epc_photos, "make_epc_photos", fake_make)

    report = create_epc_photos(products_session, today)

    assert calls == [{3: "CCC333", 4: "DDD444"}]
    assert report.waiting == 2
