import os
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from PIL import Image

from routers import photos
from services.photos import INBOX_NAME


# Папки 215 и 35 во временной папке; уведомления собираем в список
@pytest.fixture
def folders(tmp_path, monkeypatch):
    main, site, prices = tmp_path / "215", tmp_path / "35", tmp_path / "prices"
    for root in (main, site):
        for slot in range(1, 6):
            (root / str(slot)).mkdir(parents=True)
    (main / INBOX_NAME).mkdir()
    prices.mkdir()

    settings = SimpleNamespace(main1c_folder=str(main), photos_folder=str(site), pricelists_folder=str(prices))
    monkeypatch.setattr(photos, "get_settings", lambda: settings)
    monkeypatch.setattr(photos, "STATE_FILE", tmp_path / "photos_state.json")
    monkeypatch.setattr(photos, "photos_report_link", lambda name: f"https://test/{name}")

    sent = []
    monkeypatch.setattr(photos, "notify_photos", lambda report: sent.append(("photos", report)))
    monkeypatch.setattr(photos, "notify_broken_photo", lambda alert: sent.append(("broken", alert)))
    monkeypatch.setattr(photos, "notify_photos_compare", lambda diffs, link: sent.append(("compare", link)))
    monkeypatch.setattr(photos, "notify_photos_sync", lambda results, diffs, link: sent.append(("sync", link)))
    monkeypatch.setattr(photos, "notify_photos_error", lambda header, reason: sent.append(("error", header)))
    return SimpleNamespace(main=main, site=site, prices=prices, settings=settings, sent=sent)


def make_jpeg(path, size=(800, 600)):
    Image.new("RGB", size, (255, 0, 0)).save(path, format="JPEG")


# Папка от кладовщика, изменённая час назад
def make_inbox_folder(main, name, count):
    folder = main / INBOX_NAME / name
    folder.mkdir()
    old = (datetime.now() - timedelta(hours=1)).timestamp()
    for index in range(count):
        make_jpeg(folder / f"{index}.jpg")
        os.utime(folder / f"{index}.jpg", (old, old))
    os.utime(folder, (old, old))


def test_processphotos(client, folders):
    make_inbox_folder(folders.main, "39430", 2)
    make_inbox_folder(folders.main, "Новая папка", 1)

    response = client.post("/api/v1/processphotos")

    assert response.status_code == 200
    assert response.json() == {"processed": 1, "photos": 2, "skipped": 1, "errors": 0}
    assert os.listdir(folders.site / "2") == ["39430.jpg"]
    assert [kind for kind, _ in folders.sent] == ["photos"]


# Нет папки для разбора: 502 и одно уведомление, а не каждый час
def test_processphotos_folder_error(client, folders):
    (folders.main / INBOX_NAME).rmdir()

    first = client.post("/api/v1/processphotos")
    second = client.post("/api/v1/processphotos")

    assert first.status_code == 502
    assert second.status_code == 502
    assert folders.sent == [("error", "Фото товаров: разбор не выполнен")]


def test_processphotos_no_main1cfolder(client, folders):
    folders.settings.main1c_folder = None

    response = client.post("/api/v1/processphotos")

    assert response.status_code == 500
    assert response.json() == {"detail": "В .env не задан MAIN1CFOLDER"}


# Пока идёт разбор или синхронизация, второй запуск отвечает 409
def test_processphotos_locked(client, folders):
    photos.photos_lock.acquire()
    try:
        response = client.post("/api/v1/processphotos")
    finally:
        photos.photos_lock.release()

    assert response.status_code == 409


# Сравнение без синхронизации: ничего не меняем, отчёт в Excel
def test_comparephotos(client, folders):
    make_jpeg(folders.main / "1" / "100.jpg")
    make_jpeg(folders.site / "2" / "200.jpg")

    response = client.post("/api/v1/comparephotos")

    assert response.status_code == 200
    body = response.json()
    assert body["synced"] is False
    assert body["differences"] == 2
    assert body["folders"][0] == {"slot": 1, "only_main": 1, "only_site": 0, "different": 0, "wrong_case": 0}
    assert body["folders"][1] == {"slot": 2, "only_main": 0, "only_site": 1, "different": 0, "wrong_case": 0}
    assert os.listdir(folders.site / "1") == []
    assert (folders.prices / "comparephotos.xlsx").exists()
    assert folders.sent == [("compare", "https://test/comparephotos.xlsx")]


# sync=true: 35 приводится к виду 215
def test_comparephotos_sync(client, folders):
    make_jpeg(folders.main / "1" / "100.jpg")
    make_jpeg(folders.site / "2" / "200.jpg")

    response = client.post("/api/v1/comparephotos", params={"sync": True})

    assert response.status_code == 200
    assert response.json()["differences"] == 0
    assert os.listdir(folders.site / "1") == ["100.jpg"]
    assert os.listdir(folders.site / "2") == []
    assert folders.sent == [("sync", None)]


def test_comparephotos_error(client, folders):
    (folders.main / "3").rmdir()

    response = client.post("/api/v1/comparephotos", params={"sync": True})

    assert response.status_code == 502
    assert folders.sent == [("error", "Сравнение фото 215 ↔ 35 не выполнено")]


# Ошибка доступа к сетевой папке (WinError 1326) — 502 и уведомление, а не 500
def test_comparephotos_access_error(client, folders, monkeypatch):
    def denied(main, site):
        raise OSError(1326, "Неверное имя пользователя или пароль")

    monkeypatch.setattr(photos, "compare_photos", denied)

    response = client.post("/api/v1/comparephotos")

    assert response.status_code == 502
    assert folders.sent == [("error", "Сравнение фото 215 ↔ 35 не выполнено")]
