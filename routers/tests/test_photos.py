import os
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database.engine import ProductsBase, UsersBase, get_products_session, get_users_session
from database.models import PhotoRun, PhotoUpload, PhotoWeek, Users
from routers import photos
from services import photo_stats
from services.epc_photos import EpcPhotosReport, EpcCatalogError
from services import photos as photos_service
from services.photos import INBOX_NAME


# Зависимость FastAPI, которая отдаёт сессию к базе в памяти
def session_dependency(maker):
    def dependency():
        with maker() as session:
            yield session
    return dependency


# Базы товаров и сотрудников в памяти вместо настоящих (учёт фото пишется в базу товаров)
@pytest.fixture
def databases(app):
    sessions = {}
    for base, dependency in ((ProductsBase, get_products_session), (UsersBase, get_users_session)):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        base.metadata.create_all(engine)
        maker = sessionmaker(bind=engine, expire_on_commit=False)
        app.dependency_overrides[dependency] = session_dependency(maker)
        sessions[dependency] = maker
    yield SimpleNamespace(products=sessions[get_products_session], users=sessions[get_users_session])
    app.dependency_overrides.pop(get_products_session, None)
    app.dependency_overrides.pop(get_users_session, None)


# Функция проверки единственной записи о запуске схем EPC
def assert_epc_run(task_runs, status, details=None, error_message=None):
    assert len(task_runs) == 1
    run = task_runs[0]
    assert run["task_name"] == "Схемы из каталога Mazda EPC"
    assert run["schedule_time"] == "00:45"
    assert run["status"] == status
    assert run["details"] == details
    assert run["error_message"] == error_message
    assert datetime.fromisoformat(run["started"]) <= datetime.now()


# Google Sheets: подменённый лист, записи собираются в список
class FakeSheet:
    def __init__(self, values=None):
        self.values = values or {}
        self.updates = []
        self.formats = []
        self.id = 7
        self.spreadsheet = SimpleNamespace(batch_update=self.formats.append)

    def batch_get(self, ranges):
        return [self.values.get(name, []) for name in ranges]

    def batch_update(self, data, value_input_option=None):
        self.updates.append(data)


# Папки 215 и 35 во временной папке; уведомления собираем в список
@pytest.fixture
def folders(tmp_path, monkeypatch, databases):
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
    monkeypatch.setattr(photos, "notify_photos",
                        lambda report, owners, people, error: sent.append(("photos", (owners, people, error))))
    monkeypatch.setattr(photos, "notify_weekly_photos",
                        lambda summary, label, error: sent.append(("weekly", (label, error))))
    sheet = FakeSheet({"G2:H7": [["Флейснер Вл.", "0"], ["Киреев Валентин", "0"], ["Пушкарь Андрей", "0"],
                                 ["Иванов Вадим", "0"], ["Чикирев Андрей", "0"], ["Неопределено", "0"]],
                       "G29:K29": [["Флейснер В.В.", "Киреев В.В.", "Пушкарь А.А.", "Иванов В.И.", "Чикирев А.А."]],
                       "N1:T1": [["Флейснер В.В.", "Киреев В.В.", "Пушкарь А.А.", "Иванов В.И.", "Чикирев А.А.",
                                  "Неопределено", "Общее число"]]})
    monkeypatch.setattr(photo_stats, "open_sheet", lambda: sheet)
    monkeypatch.setattr(photos, "notify_broken_photo", lambda alert: sent.append(("broken", alert)))
    monkeypatch.setattr(photos, "notify_photos_compare", lambda diffs, link: sent.append(("compare", link)))
    monkeypatch.setattr(photos, "notify_photos_sync", lambda results, diffs, link: sent.append(("sync", link)))
    monkeypatch.setattr(photos, "notify_photos_error", lambda header, reason: sent.append(("error", header)))
    return SimpleNamespace(main=main, site=site, prices=prices, settings=settings, sent=sent, sheet=sheet,
                           db=databases)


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


def add_user(db, key, shortname, sid):
    with db.users() as session:
        surname, initials = shortname.split()
        session.add(Users(key=key, firstname="Имя", secondname=surname, patronymic="Отчество",
                          shortname=shortname, fullname=f"{surname} Имя Отчество", sid=sid, callcenter=False))
        session.commit()


def test_processphotos(client, folders, monkeypatch):
    add_user(folders.db, "KIREEV", "Киреев В.В.", "PySID:S-1-5-21-1-1107")
    monkeypatch.setattr(photos_service, "file_owner", lambda path: ("S-1-5-21-1-1107", "GLESS\\kireev"))
    make_inbox_folder(folders.main, "39430", 2)
    make_inbox_folder(folders.main, "Новая папка", 1)

    response = client.post("/api/v1/processphotos")

    assert response.status_code == 200
    assert response.json() == {"processed": 1, "photos": 2, "skipped": 1, "errors": 0, "sheets_written": True}
    assert os.listdir(folders.site / "2") == ["39430.jpg"]
    assert folders.sent == [("photos", ({"39430": "Киреев"}, [("Киреев В.В.", 2)], None))]
    updates = {item["range"]: item["values"] for item in folders.sheet.updates[0]}
    assert updates["A1:D1"][0][2:] == [1, 2]
    assert updates["F30:K30"][0][1:] == [0, 2, 0, 0, 0]
    assert updates["H2:H7"] == [[0], [2], [0], [0], [0], [0]]
    with folders.db.products() as session:
        upload = session.scalar(select(PhotoUpload))
        assert (upload.number, upload.photos, upload.user_key, upload.owner_account) == \
               ("39430", 2, "KIREEV", "GLESS\\kireev")
        assert session.scalar(select(PhotoRun)).sheets_written is True


# Google Sheets недоступен: разбор проходит, в карточке предупреждение, при следующем разборе дописывается
def test_processphotos_sheets_error(client, folders, monkeypatch):
    def broken():
        raise ConnectionError("нет сети")

    monkeypatch.setattr(photo_stats, "open_sheet", broken)
    make_inbox_folder(folders.main, "100", 1)

    response = client.post("/api/v1/processphotos")

    assert response.status_code == 200
    assert response.json()["sheets_written"] is False
    assert folders.sent == [("photos", ({"100": "Неопределено"}, [("Неопределено", 1)],
                                        "ConnectionError: нет сети"))]

    monkeypatch.setattr(photo_stats, "open_sheet", lambda: folders.sheet)
    response = client.post("/api/v1/processphotos")

    assert response.json()["sheets_written"] is True
    assert {item["range"] for item in folders.sheet.updates[0]} >= {"A1:D1", "F30:K30", "H2:H7", "I2"}
    with folders.db.products() as session:
        assert session.scalar(select(PhotoRun)).sheets_written is True


# Неделя: база, строка в таблице, карточка
def test_weeklyphotos(client, folders):
    start, end = photo_stats.week_bounds(datetime.now())
    with folders.db.products() as session:
        session.add(PhotoRun(processed_at=start + timedelta(days=1), folders=2, photos=7, sheets_written=True))
        session.add(PhotoUpload(run_id=1, processed_at=start + timedelta(days=1), number="1", photos=5,
                                user_key="KIREEV", user_name="Киреев В.В."))
        session.add(PhotoUpload(run_id=1, processed_at=start + timedelta(days=1), number="2", photos=2,
                                owner_account="GLESS\\new"))
        session.add(PhotoUpload(run_id=1, processed_at=end, number="3", photos=4, user_name="Киреев В.В."))
        session.commit()

    response = client.post("/api/v1/weeklyphotos")

    assert response.status_code == 200
    assert response.json() == {"week_start": start.date().isoformat(),
                               "week_end": (end - timedelta(days=1)).date().isoformat(),
                               "total": 7, "people": {"Киреев В.В.": 5, "Неопределено": 2},
                               "sheets_written": True}
    label = photo_stats.week_label(start, end)
    week_row, counters, stamp = folders.sheet.updates[0]
    assert week_row == {"range": "M2:T2", "values": [[label, 0, 5, 0, 0, 0, 2, 7]]}
    # Блок 2 — уже новая неделя: Киреев 4 (загрузка ровно в начале новой недели), остальные 0
    assert counters == {"range": "H2:H7", "values": [[0], [4], [0], [0], [0], [0]]}
    assert stamp["range"] == "I2"
    assert folders.sheet.formats == [{"requests": [photo_stats.borders_request(7, "M2:T2")]}]
    assert folders.sent == [("weekly", (label, None))]
    with folders.db.products() as session:
        weeks = {week.person: week.photos for week in session.scalars(select(PhotoWeek))}
    assert weeks == {"Киреев В.В.": 5, "Неопределено": 2}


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


# ---------- Схемы из каталога Mazda EPC ----------

# Ручка epcphotos: сервис и уведомления подменены, итог — в sent
@pytest.fixture
def epc(folders, monkeypatch):
    monkeypatch.setattr(photos, "notify_epc_photos", lambda report: folders.sent.append(("epc", report.created)))
    monkeypatch.setattr(photos, "notify_epc_photos_error", lambda reason: folders.sent.append(("epc_error", reason)))
    return folders


def test_epcphotos(client, epc, monkeypatch, task_runs):
    report = EpcPhotosReport(created=3, removed=1, kept=10, not_found=2, pending=5, waiting=4, errors=["7: ValueError: плохой TIF"])
    monkeypatch.setattr(photos, "create_epc_photos", lambda session: report)

    response = client.post("/api/v1/epcphotos")

    assert response.status_code == 200
    assert response.json() == {"created": 3, "removed": 1, "kept": 10, "not_found": 2, "pending": 5, "waiting": 4, "total": 13,
                               "errors": ["7: ValueError: плохой TIF"]}
    assert epc.sent == [("epc", 3)]
    assert_epc_run(task_runs, "ok", details="Создано: 3 · Удалено: 1 · Не найдено: 2 · Ошибок: 1")


def test_epcphotos_catalog_error(client, epc, monkeypatch, task_runs):
    def broken(session):
        raise EpcCatalogError("В .env не задан EPCFOLDER")

    monkeypatch.setattr(photos, "create_epc_photos", broken)

    response = client.post("/api/v1/epcphotos")

    assert response.status_code == 503
    assert response.json()["detail"] == "В .env не задан EPCFOLDER"
    assert epc.sent == [("epc_error", "В .env не задан EPCFOLDER")]
    assert_epc_run(task_runs, "error", error_message="В .env не задан EPCFOLDER")


def test_epcphotos_unexpected_error(client, epc, monkeypatch, task_runs):
    def broken(session):
        raise RuntimeError("сбой")

    monkeypatch.setattr(photos, "create_epc_photos", broken)

    response = client.post("/api/v1/epcphotos")

    assert response.status_code == 500
    assert epc.sent == [("epc_error", "RuntimeError: сбой")]
    assert_epc_run(task_runs, "error", error_message="RuntimeError: сбой")


# Длинный многострочный текст ошибки на дашборде обрезается, а в ответе и в Telegram остаётся целиком
def test_epcphotos_long_error_is_shortened(client, epc, monkeypatch, task_runs):
    message = "сбой " + "x" * 400 + "\n[SQL: SELECT 1]"

    def broken(session):
        raise RuntimeError(message)

    monkeypatch.setattr(photos, "create_epc_photos", broken)

    response = client.post("/api/v1/epcphotos")

    assert response.status_code == 500
    assert response.json()["detail"] == f"RuntimeError: {message}"
    assert epc.sent == [("epc_error", f"RuntimeError: {message}")]
    assert_epc_run(task_runs, "error", error_message="RuntimeError: сбой " + "x" * 280 + "…")
