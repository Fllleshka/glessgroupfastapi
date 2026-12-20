from datetime import datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from database.engine import ProductsBase
from database.models import PhotoUpload, PhotoWeek
from services import photo_stats
from services.photo_stats import (normalize_sid, people_by_sid, surname, save_run, pending_runs, run_card_data,
                                  build_runs_update, sync_sheets, week_bounds, week_label, week_summary,
                                  save_week, build_week_update, build_counters_update, write_week, column_letter,
                                  to_int, Person,
                                  WeekSummary, UnknownOwner)
from services.photos import Upload

NOW = datetime(2026, 12, 11, 14, 0, 5)

BLOCK2 = [["Флейснер Вл.", "0"], ["Киреев Валентин", "10"], ["Пушкарь Андрей", "3"], ["Иванов Вадим", ""],
          ["Чикирев Андрей", "0"], ["Неопределено", "1"]]
HEADER4 = [["Флейснер В.В.", "Киреев В.В.", "Пушкарь А.А.", "Иванов В.И.", "Чикирев А.А."]]
HEADER5 = [["Флейснер В.В.", "Киреев В.В.", "Пушкарь А.А.", "Иванов В.И.", "Чикирев А.А.", "Неопределено",
            "Общее число"]]


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    ProductsBase.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


PEOPLE = {"S-1-5-21-1-1107": Person("KIREEV", "Киреев В.В."), "S-1-5-21-1-1108": Person("SEKACHEV", "Секачев С.Ю.")}


class FakeSheet:
    def __init__(self, values):
        self.values = values
        self.updates = []
        self.formats = []
        # Лист в таблице: id листа и таблица с batch_update (границы)
        self.id = 7
        self.spreadsheet = SimpleNamespace(batch_update=self.formats.append)

    def batch_get(self, ranges):
        return [self.values.get(name, []) for name in ranges]

    def batch_update(self, data, value_input_option=None):
        assert value_input_option == "USER_ENTERED"
        self.updates.append(data)


# ---------- Сотрудники ----------

@pytest.mark.parametrize("value, expected", [("PySID:S-1-5-21-1-1107", "S-1-5-21-1-1107"),
                                             (" s-1-5-21-1-1107 ", "S-1-5-21-1-1107"), ("", None), (None, None)])
def test_normalize_sid(value, expected):
    assert normalize_sid(value) == expected


def test_people_by_sid():
    users = [SimpleNamespace(key="KIREEV", shortname="Киреев В.В.", sid="PySID:S-1-5-21-1-1107"),
             SimpleNamespace(key="NOSID", shortname="Без Сида", sid=None)]
    assert people_by_sid(users) == {"S-1-5-21-1-1107": Person("KIREEV", "Киреев В.В.")}


def test_surname():
    assert surname("Киреев В.В.") == surname("Киреев Валентин") == "киреев"
    assert surname("") == ""


def test_helpers():
    assert [column_letter(i) for i in (1, 6, 11, 20, 27)] == ["A", "F", "K", "T", "AA"]
    assert [to_int(v) for v in ("12", "1 234", "12,0", "", None, "абв")] == [12, 1234, 12, 0, 0, 0]


# ---------- База и карточка ----------

def test_save_run(session):
    uploads = [Upload("39430", 5, "s-1-5-21-1-1107", "GLESS\\kireev"), Upload("40112", 3, "S-9", "GLESS\\new"),
               Upload("40115", 2)]

    run = save_run(session, uploads, PEOPLE, NOW)

    assert (run.folders, run.photos, run.sheets_written) == (3, 10, False)
    rows = [(u.number, u.user_key, u.user_name, u.owner_account) for u in session.scalars(select(PhotoUpload))]
    assert rows == [("39430", "KIREEV", "Киреев В.В.", "GLESS\\kireev"), ("40112", None, None, "GLESS\\new"),
                    ("40115", None, None, None)]
    owners, people = run_card_data(pending_runs(session)[0][1])
    assert owners == {"39430": "Киреев", "40112": "Неопределено", "40115": "Неопределено"}
    assert people == [("Киреев В.В.", 5), ("Неопределено", 5)]


# ---------- Google Sheets: разбор ----------

def test_build_runs_update_first():
    run = SimpleNamespace(processed_at=NOW, folders=2, photos=8)
    uploads = [SimpleNamespace(user_name="Киреев В.В.", photos=5), SimpleNamespace(user_name="Пушкарь А.А.", photos=3)]
    values = {"A:A": [["№"]], "F:F": [], "G2:H7": BLOCK2, "G29:K29": HEADER4}

    assert build_runs_update(values, [(run, uploads)]) == [
        {"range": "A2:D2", "values": [[1, "11.12.2026 14:00:05", 2, 8]]},
        {"range": "F30:K30", "values": [["11.12.2026 14:00", 0, 5, 3, 0, 0]]},
        {"range": "H2:H7", "values": [[0], [15], [6], [0], [0], [1]]},
        {"range": "I2", "values": [["11.12.2026 14:00"]]},
    ]


# Несколько незаписанных разборов подряд; ненайденные и сотрудники не из таблицы — в «Неопределено»
def test_build_runs_update_pending_and_unknown():
    first = SimpleNamespace(processed_at=datetime(2026, 12, 11, 13, 0), folders=1, photos=2)
    second = SimpleNamespace(processed_at=NOW, folders=2, photos=6)
    values = {"A:A": [["№"], [1], [2]], "F:F": [[""]] * 29 + [["11.12.2026 12:00"]], "G2:H7": BLOCK2,
              "G29:K29": HEADER4}
    runs = [(first, [SimpleNamespace(user_name=None, photos=2)]),
            (second, [SimpleNamespace(user_name="Секачев С.Ю.", photos=4),
                      SimpleNamespace(user_name="Киреев В.В.", photos=2)])]

    updates = {item["range"]: item["values"] for item in build_runs_update(values, runs)}

    assert updates["A4:D4"] == [[3, "11.12.2026 13:00:00", 1, 2]]
    assert updates["A5:D5"] == [[4, "11.12.2026 14:00:05", 2, 6]]
    assert updates["F31:K31"] == [["11.12.2026 13:00", 0, 0, 0, 0, 0]]
    assert updates["F32:K32"] == [["11.12.2026 14:00", 0, 2, 0, 0, 0]]
    assert updates["H2:H7"] == [[0], [12], [3], [0], [0], [7]]
    assert updates["I2"] == [["11.12.2026 14:00"]]


def test_sync_sheets(session):
    save_run(session, [Upload("39430", 5, "S-1-5-21-1-1107")], PEOPLE, NOW)
    sheet = FakeSheet({"A:A": [["№"]], "G2:H7": BLOCK2, "G29:K29": HEADER4})

    assert sync_sheets(session, lambda: sheet) is None
    assert len(sheet.updates) == 1
    assert pending_runs(session) == []
    # Писать нечего — таблицу не открываем
    assert sync_sheets(session, lambda: pytest.fail("таблицу открывать не нужно")) is None


def test_sync_sheets_error(session):
    save_run(session, [Upload("39430", 5)], PEOPLE, NOW)

    def broken():
        raise photo_stats.SheetsError("в .env не задан GOOGLESHEETKEY")

    assert sync_sheets(session, broken) == "SheetsError: в .env не задан GOOGLESHEETKEY"
    assert len(pending_runs(session)) == 1


def test_open_sheet_without_key(monkeypatch):
    monkeypatch.setattr(photo_stats, "get_settings", lambda: SimpleNamespace(google_sheet_key=None))
    with pytest.raises(photo_stats.SheetsError, match="GOOGLESHEETKEY"):
        photo_stats.open_sheet()


def test_open_sheet_without_key_file(monkeypatch, tmp_path):
    monkeypatch.setattr(photo_stats, "get_settings", lambda: SimpleNamespace(google_sheet_key="abc"))
    monkeypatch.setattr(photo_stats, "KEY_FILE", tmp_path / "keyforgooglesheets.json")
    with pytest.raises(photo_stats.SheetsError, match="keyforgooglesheets.json"):
        photo_stats.open_sheet()


# ---------- Неделя ----------

@pytest.mark.parametrize("now, start, end", [
    (datetime(2026, 12, 12, 2, 0), datetime(2026, 12, 5), datetime(2026, 12, 12)),     # суббота 02:00
    (datetime(2026, 12, 11, 23, 59), datetime(2026, 11, 28), datetime(2026, 12, 5)),   # пятница — неделя ещё идёт
    (datetime(2026, 12, 13, 10, 0), datetime(2026, 12, 5), datetime(2026, 12, 12)),    # воскресенье
])
def test_week_bounds(now, start, end):
    assert week_bounds(now) == (start, end)


def test_week_label():
    assert week_label(datetime(2026, 12, 5), datetime(2026, 12, 12)) == "05.12–11.12.2026"


def add_upload(session, moment, number, photos, user_name=None, account=None, sid=None):
    session.add(PhotoUpload(run_id=1, processed_at=moment, number=number, photos=photos, user_name=user_name,
                            owner_account=account, owner_sid=sid))


def test_week_summary_and_save(session):
    start, end = datetime(2026, 12, 5), datetime(2026, 12, 12)
    add_upload(session, datetime(2026, 12, 5, 0, 0), "1", 5, "Киреев В.В.")
    add_upload(session, datetime(2026, 12, 8, 10, 0), "2", 3, "Пушкарь А.А.")
    add_upload(session, datetime(2026, 12, 9, 10, 0), "3", 5, "Пушкарь А.А.")
    add_upload(session, datetime(2026, 12, 10, 10, 0), "4", 2, account="GLESS\\new")
    add_upload(session, datetime(2026, 12, 10, 11, 0), "5", 1, account="GLESS\\new")
    add_upload(session, datetime(2026, 12, 10, 12, 0), "6", 4, sid="S-1-5-21-9")
    add_upload(session, datetime(2026, 12, 12, 0, 0), "7", 5, "Киреев В.В.")      # уже следующая неделя
    add_upload(session, datetime(2026, 12, 4, 23, 59), "8", 5, "Киреев В.В.")     # прошлая неделя
    session.commit()

    summary = week_summary(session, start, end)

    assert summary.people == [("Пушкарь А.А.", 8), ("Киреев В.В.", 5)]
    assert summary.unknown_photos == 7
    assert summary.unknown_owners == [UnknownOwner("S-1-5-21-9", 4, ["6"]), UnknownOwner("GLESS\\new", 3, ["4", "5"])]
    assert summary.total == 20

    save_week(session, summary)
    save_week(session, summary)   # повторный запуск за ту же неделю не дублирует
    rows = {(w.week_start.isoformat(), w.person): w.photos for w in session.scalars(select(PhotoWeek))}
    assert rows == {("2026-12-05", "Пушкарь А.А."): 8, ("2026-12-05", "Киреев В.В."): 5,
                    ("2026-12-05", "Неопределено"): 7}


def test_build_week_update():
    summary = WeekSummary(datetime(2026, 12, 5), datetime(2026, 12, 12),
                          people=[("Пушкарь А.А.", 8), ("Секачев С.Ю.", 2), ("Киреев В.В.", 5)],
                          unknown_photos=7, total=22)

    assert build_week_update({"M:M": [["Дата обработки"]], "N1:T1": HEADER5}, summary) == [
        {"range": "M2:T2", "values": [["05.12–11.12.2026", 0, 5, 8, 0, 0, 9, 22]]}]
    # Неделя уже в таблице — та же строка
    labels = [["Дата обработки"], ["28.11–04.12.2026"], ["05.12–11.12.2026"], ["12.12–18.12.2026"]]
    assert build_week_update({"M:M": labels, "N1:T1": HEADER5}, summary)[0]["range"] == "M3:T3"


SOLID = {"style": "SOLID"}
# Границы строки M2:T2 на листе с id 7: строка 2 → индекс 1, M → 12, T → 19 (конец 20, не включительно)
BORDERS = {"requests": [{"updateBorders": {
    "range": {"sheetId": 7, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 12, "endColumnIndex": 20},
    "top": SOLID, "bottom": SOLID, "left": SOLID, "right": SOLID, "innerVertical": SOLID}}]}


def test_write_week():
    summary = WeekSummary(datetime(2026, 12, 5), datetime(2026, 12, 12))
    sheet = FakeSheet({"M:M": [["Дата обработки"]], "N1:T1": HEADER5})

    assert write_week(summary, lambda: sheet) is None
    assert sheet.updates == [[{"range": "M2:T2", "values": [["05.12–11.12.2026", 0, 0, 0, 0, 0, 0, 0]]}]]
    # Строка недели обведена со всех сторон
    assert sheet.formats == [BORDERS]


@pytest.mark.parametrize("a1_range, grid", [
    ("M2:T2", {"sheetId": 7, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 12, "endColumnIndex": 20}),
    ("M15:T15", {"sheetId": 7, "startRowIndex": 14, "endRowIndex": 15, "startColumnIndex": 12, "endColumnIndex": 20}),
    ("A1:AA1", {"sheetId": 7, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": 0, "endColumnIndex": 27}),
    ("'Фотографии'!M2:T2", {"sheetId": 7, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 12,
                            "endColumnIndex": 20}),
])
def test_borders_request(a1_range, grid):
    request = photo_stats.borders_request(7, a1_range)["updateBorders"]
    assert request["range"] == grid
    assert {side: request[side] for side in ("top", "bottom", "left", "right", "innerVertical")} == {
        "top": SOLID, "bottom": SOLID, "left": SOLID, "right": SOLID, "innerVertical": SOLID}


# Блок 2 после недели — фото текущей недели, а не накопленные; кто не в списке — в «Неопределено»
def test_build_counters_update():
    current = WeekSummary(datetime(2026, 12, 19), datetime(2026, 12, 19, 2, 0),
                          people=[("Чикирев А.А.", 10), ("Пушкарь А.А.", 4), ("Секачев С.Ю.", 2)],
                          unknown_photos=3, total=19)

    assert build_counters_update(BLOCK2, current, datetime(2026, 12, 19, 2, 0, 7)) == [
        {"range": "H2:H7", "values": [[0], [0], [4], [0], [10], [5]]},
        {"range": "I2", "values": [["19.12.2026 02:00"]]}]


def test_write_week_with_current():
    summary = WeekSummary(datetime(2026, 12, 12), datetime(2026, 12, 19), people=[("Чикирев А.А.", 49)], total=49)
    current = WeekSummary(datetime(2026, 12, 19), datetime(2026, 12, 19, 2, 0), people=[("Киреев В.В.", 5)], total=5)
    sheet = FakeSheet({"M:M": [["Дата обработки"]], "N1:T1": HEADER5, "G2:H7": BLOCK2})

    assert write_week(summary, lambda: sheet, current=current, moment=datetime(2026, 12, 19, 2, 0)) is None
    assert sheet.updates == [[{"range": "M2:T2", "values": [["12.12–18.12.2026", 0, 0, 0, 0, 49, 0, 49]]},
                              {"range": "H2:H7", "values": [[0], [5], [0], [0], [0], [0]]},
                              {"range": "I2", "values": [["19.12.2026 02:00"]]}]]


# gspread.batch_update дописывает в переданные словари имя листа — границы всё равно на M2:T2
def test_write_week_gspread_renames_ranges():
    class GspreadLikeSheet(FakeSheet):
        def batch_update(self, data, value_input_option=None):
            for item in data:
                item["range"] = f"'Фотографии'!{item['range']}"
            super().batch_update(data, value_input_option)

    sheet = GspreadLikeSheet({"M:M": [["Дата обработки"]], "N1:T1": HEADER5})
    assert write_week(WeekSummary(datetime(2026, 12, 5), datetime(2026, 12, 12)), lambda: sheet) is None
    assert sheet.formats == [BORDERS]


# Границы не легли — данные уже записаны, ошибкой это не считаем
def test_write_week_borders_error():
    def quota(body):
        raise RuntimeError("quota")

    sheet = FakeSheet({"M:M": [["Дата обработки"]], "N1:T1": HEADER5})
    sheet.spreadsheet = SimpleNamespace(batch_update=quota)
    assert write_week(WeekSummary(datetime(2026, 12, 5), datetime(2026, 12, 12)), lambda: sheet) is None
    assert len(sheet.updates) == 1
