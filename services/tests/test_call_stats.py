from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace

import pytest
import requests
from pydantic import SecretStr
from sqlalchemy import select

from database.models import CallRecord
from services import beeline, call_stats
from services.call_stats import (OMSK, DayCallStats, ManagerDay, MissedCall, api_time, card_text, create_call_stats,
                                 day_bounds, day_stats, is_work_time, parse_call, save_calls, talk_text, write_days)

# Среда
DAY = date(2026, 12, 23)

MANAGERS = [SimpleNamespace(shortname="Иванов И.И.", shortnumber=207),
            SimpleNamespace(shortname="Петров П.П.", shortnumber=208),
            SimpleNamespace(shortname="Сидоров С.С.", shortnumber=209)]
WORKED = {"Иванов И.И.": True, "Петров П.П.": True, "Сидоров С.С.": False}


def millis(day, hour, minute, second=0):
    return int(datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=OMSK).timestamp() * 1000)


# Входящий на многоканальный 6080; extension — кто принял, None — пропущен
def incoming(key, hour, minute, phone, extension=None, day=DAY, duration=60000):
    return {"keyId": key, "startTime": millis(day, hour, minute), "direction": "INB",
            "status": "RECEIVED_BY_ABONENT" if extension else "INBMISSED_BY_ABONENT",
            "from": {"phone": phone, "abonent": None},
            "to": {"phone": "4002", "abonent": None, "clientService": {"extension": 4002}},
            "inboundPhone": "9000006080", "duration": duration, "isInternalCall": False,
            "receivedByAbonents": [{"extension": extension}] if extension else []}


def outgoing(key, hour, minute, phone, extension, status="PLACED", day=DAY, duration=30000):
    return {"keyId": key, "startTime": millis(day, hour, minute), "direction": "OUT", "status": status,
            "from": {"phone": "9000000207", "abonent": {"extension": extension}},
            "to": {"phone": phone, "abonent": None}, "inboundPhone": "", "duration": duration,
            "isInternalCall": False, "receivedByAbonents": []}


def direct(key, hour, minute, phone, extension, received=True, day=DAY, duration=20000):
    return {"keyId": key, "startTime": millis(day, hour, minute), "direction": "INB",
            "status": "RECEIVED_BY_ABONENT" if received else "INBMISSED_BY_ABONENT",
            "from": {"phone": phone, "abonent": None},
            "to": {"phone": "9000000207", "abonent": {"extension": extension}}, "inboundPhone": "",
            "duration": duration, "isInternalCall": False, "receivedByAbonents": []}


def records(*calls):
    return [SimpleNamespace(**parse_call(call)) for call in calls]


def stats_of(*calls):
    return day_stats(DAY, records(*calls), MANAGERS, WORKED)


# Небольшой день: в рабочее время 8 звонков (принято 7), вне рабочего 3 (принят 1)
def sample_calls():
    calls = [incoming(f"w{i}", 10, i, f"900000001{i}", 207) for i in range(7)]
    calls += [incoming("lost", 13, 41, "9000003428"),
              incoming("off-ok", 17, 0, "9000000030", 208),
              incoming("off-1", 18, 0, "9000000031"),
              incoming("off-2", 8, 59, "9000000032"),
              outgoing("out-1", 11, 0, "9000000040", 207),
              outgoing("out-2", 11, 5, "9000000041", 208, status="OUTMISSED"),
              direct("dir-1", 12, 0, "9000000050", 208),
              direct("dir-2", 12, 1, "9000000051", 208, received=False)]
    return calls


# ---------- Разбор ----------

def test_parse_multichannel_received():
    parsed = parse_call(incoming("k1", 10, 0, "9000000001", 207, duration=94700))

    assert parsed == {"key_id": "k1", "start_time": datetime(2026, 12, 23, 4, 0), "direction": "INB",
                      "status": "RECEIVED_BY_ABONENT", "inbound_phone": "9000006080",
                      "client_phone": "9000000001", "extension": 207, "duration_ms": 94700, "is_internal": False}


def test_parse_missed_direct_outgoing_internal():
    missed = parse_call(incoming("k2", 10, 0, "9000000001"))
    straight = parse_call(direct("k3", 10, 0, "9000000002", 208))
    out = parse_call(outgoing("k4", 10, 0, "9000000003", 209))
    internal = parse_call({**outgoing("k5", 10, 0, "207", 208), "isInternalCall": True})

    assert (missed["extension"], missed["status"]) == (None, "INBMISSED_BY_ABONENT")
    assert (straight["extension"], straight["client_phone"], straight["inbound_phone"]) == (208, "9000000002", "")
    assert (out["extension"], out["client_phone"]) == (209, "9000000003")
    assert internal["is_internal"] is True


# ---------- Время ----------

def test_day_bounds_omsk():
    start, end = day_bounds(DAY)

    assert (api_time(start), api_time(end)) == ("2026-12-22T18:00:00.000Z", "2026-12-23T18:00:00.000Z")


@pytest.mark.parametrize("moment, weekday, expected", [
    (time(15, 59), 2, True), (time(16, 0), 2, False), (time(10, 0), 6, True), (time(9, 59), 6, False),
    (time(9, 0), 0, True), (time(18, 59), 4, True), (time(16, 59), 5, True), (time(17, 0), 5, False),
])
def test_is_work_time(moment, weekday, expected):
    assert is_work_time(moment, weekday) is expected


# ---------- Расчёт ----------

def test_day_stats():
    stats = stats_of(*sample_calls(), {**incoming("int", 10, 30, "207"), "isInternalCall": True},
                     incoming("next", 10, 0, "9000000099", day=DAY + timedelta(days=1)))

    assert (stats.work_total, stats.work_received, stats.work_missed, stats.work_percent) == (8, 7, 1, 88)
    assert (stats.off_total, stats.off_received, stats.off_missed) == (3, 1, 2)
    assert (stats.off_missed_numbers, stats.off_called_back) == (2, 0)
    assert stats.no_callback == [MissedCall("08:59", "0032"), MissedCall("13:41", "3428"),
                                 MissedCall("18:00", "0031")]
    assert stats.managers == [
        ManagerDay("Иванов И.И.", 207, True, accepted_6080=7, outgoing_placed=1, outgoing_total=1, talk_ms=450000),
        ManagerDay("Петров П.П.", 208, True, accepted_6080=1, direct_received=1, direct_missed=1, outgoing_total=1,
                   talk_ms=80000),
        ManagerDay("Сидоров С.С.", 209, False)]


def test_no_calls():
    stats = stats_of()

    assert (stats.work_total, stats.work_percent, stats.no_callback) == (0, None, [])


MISSED = incoming("m", 13, 0, "9000000001")
NEXT = DAY + timedelta(days=1)


@pytest.mark.parametrize("later, lost", [
    ([outgoing("a", 14, 0, "9000000001", 207)], 0),
    ([outgoing("a", 14, 0, "79000000001", 207)], 0),
    ([outgoing("a", 14, 0, "9000000001", 207, status="OUTMISSED")], 1),
    ([outgoing("a", 12, 0, "9000000001", 207)], 1),
    ([incoming("a", 14, 0, "9000000001", 207)], 0),
    ([direct("a", 14, 0, "9000000001", 207)], 0),
    ([outgoing("a", 18, 59, "9000000001", 207, day=NEXT)], 0),
    ([outgoing("a", 19, 0, "9000000001", 207, day=NEXT)], 1),
])
def test_callback(later, lost):
    assert len(stats_of(MISSED, *later).no_callback) == lost


def test_repeated_misses_one_number():
    stats = stats_of(MISSED, incoming("m2", 13, 5, "9000000001"), incoming("m3", 17, 0, "9000000001"))

    assert stats.no_callback == [MissedCall("13:00", "0001")]
    assert (stats.off_missed_numbers, stats.off_called_back) == (1, 0)


def test_off_hours_called_back():
    stats = stats_of(incoming("m", 17, 0, "9000000001"), outgoing("a", 9, 10, "9000000001", 207, day=NEXT))

    assert (stats.off_missed_numbers, stats.off_called_back, stats.no_callback) == (1, 1, [])


# ---------- Карточка и строка ----------

def card_stats():
    return DayCallStats(DAY, work_total=24, work_received=21, off_total=7, off_received=1, off_missed_numbers=4,
                        no_callback=[MissedCall("13:41", "3428")],
                        managers=[ManagerDay("Иванов И.И.", 207, True, accepted_6080=13, outgoing_placed=4,
                                             outgoing_total=4, talk_ms=1571000),
                                  ManagerDay("Петров П.П.", 208, None, accepted_6080=8, outgoing_placed=1,
                                             outgoing_total=3, direct_received=2, talk_ms=482000),
                                  ManagerDay("Сидоров С.С.", 209, False)])


def test_card_text():
    assert card_text(card_stats()) == (
        "📞 Звонки 6080 за 23.12.2026 (ср)\n"
        "В рабочее время: 24 · принято 21 (88%) · пропущено 3\n"
        "Без перезвона: 1 — 13:41 …3428\n"
        "Вне рабочего времени: 7 · перезвонили 0 из 4\n"
        "\n"
        "Иванов — 13 с 6080 · исходящих 4/4 · 0:26:11\n"
        "Петров — 8 · 1/3 · 0:08:02\n"
        "Сидоров — выходной")


def test_card_text_provisional():
    stats = card_stats()
    stats.provisional = True

    lines = card_text(stats).split("\n")

    assert lines[2] == "Без перезвона (пока): 1 — 13:41 …3428"
    assert lines[3] == "Вне рабочего времени: 7 · перезвонили 0 из 4 (пока)"


# Срок перезвона за среду — закрытие четверга, 19:00
@pytest.mark.parametrize("now, provisional", [
    (datetime(2026, 12, 24, 0, 15, tzinfo=OMSK), True),
    (datetime(2026, 12, 24, 18, 59, tzinfo=OMSK), True),
    (datetime(2026, 12, 24, 19, 0, tzinfo=OMSK), False),
])
def test_create_call_stats_provisional(products_session, schedule, now, provisional):
    stats = create_call_stats(products_session, DAY, MANAGERS, fetcher=lambda a, b: [],
                              opener=lambda: FakeSpreadsheet(), now=now)

    assert stats.provisional is provisional
    assert ("(пока)" in card_text(stats)) is provisional


def test_card_text_sheets_error():
    stats = card_stats()
    stats.sheets_error = "SheetsError: нет ключа"

    assert card_text(stats).endswith("⚠️ Google Sheets не обновлён (SheetsError: нет ключа)")


def test_talk_text():
    assert [talk_text(s) for s in (0, 59, 3661)] == ["0:00:00", "0:00:59", "1:01:01"]


# ---------- Раскладка листа ----------

LABELS = call_stats.COMMON_LABELS
BLOCK = call_stats.MANAGER_LABELS
NAMES = ["Иванов", "Петров", "Сидоров"]


def test_sheet_labels_round_trip():
    labels = call_stats.sheet_labels(NAMES)

    assert call_stats.read_titles(labels) == NAMES
    assert labels[11:13] == ["Иванов", "Принял с 6080"]
    assert labels[-1] == "Время сбора"
    assert call_stats.read_titles(labels[:-1]) is None
    assert call_stats.read_titles(["Что-то своё"]) is None


def test_layout_managers():
    managers = card_stats().managers

    assert call_stats.layout_managers([], managers) == (NAMES, [11, 19, 27])
    # Ушедший остаётся на месте, новые — в конце
    assert call_stats.layout_managers(["Петров", "Ушедший"], managers) == (
        ["Петров", "Ушедший", "Иванов", "Сидоров"], [27, 11, 35])
    # Однофамилец получает блок с коротким ФИО
    namesakes = [ManagerDay("Иванов И.И.", 207), ManagerDay("Иванов П.П.", 210)]
    assert call_stats.layout_managers(["Иванов"], namesakes)[0] == ["Иванов", "Иванов П.П."]


def test_add_day_columns():
    header = ["Показатель", "30.12.2026", "02.01.2027"]

    assert call_stats.add_day_columns([], [DAY]) == (["Показатель", "23.12.2026"], [])
    assert call_stats.add_day_columns(header, [date(2027, 1, 2)]) == (header, [])
    assert call_stats.add_day_columns(header, [date(2027, 1, 3)]) == ([*header, "03.01.2027"], [])
    # Порядок по дате, а не по тексту: смена года
    assert call_stats.add_day_columns(header, [date(2027, 1, 1), date(2026, 12, 31)]) == (
        ["Показатель", "30.12.2026", "31.12.2026", "01.01.2027", "02.01.2027"], [2, 3])


# ---------- Google Sheets ----------

# Лист в памяти: значения и фон по (строка, колонка), правила условного форматирования
class FakeSheet:
    title = "Звонки"
    id = 5

    def __init__(self, row_count=100, col_count=40):
        self.row_count = row_count
        self.col_count = col_count
        self.values = {}
        self.colors = {}
        self.rules = []
        self.merged = False

    def set_rows(self, rows):
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                if value != "":
                    self.values[r, c] = value

    # Как gspread: пустой хвост строк и колонок отрезан
    def batch_get(self, ranges):
        assert ranges == ["A:A", "1:2"]
        return [self.trim([self.row(r, 1) for r in range(self.row_count)]),
                self.trim([self.row(r, self.col_count) for r in range(2)])]

    def row(self, r, width):
        return self.trim([self.values.get((r, c), "") for c in range(width)])

    @staticmethod
    def trim(items):
        while items and items[-1] in ("", []):
            items.pop()
        return items

    def column(self, c):
        return self.trim([self.values.get((r, c), "") for r in range(self.row_count)])

    def apply(self, request):
        [(kind, body)] = request.items()
        if kind == "insertDimension":
            span = body["range"]
            axis = 0 if span["dimension"] == "ROWS" else 1
            start, count = span["startIndex"], span["endIndex"] - span["startIndex"]
            assert start < (self.row_count, self.col_count)[axis]

            def shift(key):
                moved = list(key)
                if moved[axis] >= start:
                    moved[axis] += count
                return tuple(moved)

            self.values = {shift(key): value for key, value in self.values.items()}
            self.colors = {shift(key): value for key, value in self.colors.items()}
            self.grow(span["dimension"], count)
        elif kind == "appendDimension":
            self.grow(body["dimension"], body["length"])
        elif kind == "unmergeCells":
            self.merged = False
        elif kind == "updateCells" and "range" in body:
            self.values, self.colors = {}, {}
        elif kind == "updateCells":
            start = body["start"]
            for offset, row in enumerate(body["rows"]):
                key = (start["rowIndex"] + offset, start["columnIndex"])
                assert key[0] < self.row_count and key[1] < self.col_count
                self.values.pop(key, None)
                for value in row["values"][0].get("userEnteredValue", {}).values():
                    if value != "":
                        self.values[key] = value
        elif kind == "repeatCell":
            grid = body["range"]
            color = body["cell"]["userEnteredFormat"].get("backgroundColor")
            if color:
                for r in range(grid["startRowIndex"], grid["endRowIndex"]):
                    for c in range(grid["startColumnIndex"], grid["endColumnIndex"]):
                        self.colors[r, c] = color
        elif kind == "addConditionalFormatRule":
            self.rules.insert(body["index"], body["rule"])
        elif kind == "deleteConditionalFormatRule":
            del self.rules[body["index"]]

    def grow(self, dimension, count):
        if dimension == "ROWS":
            self.row_count += count
        else:
            self.col_count += count


class FakeSpreadsheet:
    def __init__(self, sheet=None):
        self.sheet = sheet
        self.created = []
        self.requests = []

    def worksheets(self):
        return [SimpleNamespace(title="Фотографии"), *([self.sheet] if self.sheet else [])]

    def add_worksheet(self, title, rows, cols):
        self.created.append((title, rows, cols))
        self.sheet = FakeSheet(rows, cols)
        return self.sheet

    def fetch_sheet_metadata(self, params=None):
        return {"sheets": [{"properties": {"sheetId": self.sheet.id}, "conditionalFormats": list(self.sheet.rules)}]}

    def batch_update(self, body):
        self.requests.append(body["requests"])
        for request in body["requests"]:
            self.sheet.apply(request)


COLLECTED = datetime(2026, 12, 24, 0, 15)


def day_of(day, managers=None):
    stats = card_stats()
    stats.day = day
    if managers is not None:
        stats.managers = managers
    return stats


def write(spreadsheet, *days):
    return write_days(list(days), COLLECTED, lambda: spreadsheet)


def test_write_days_creates_sheet():
    spreadsheet = FakeSpreadsheet()

    assert write(spreadsheet, day_of(date(2026, 12, 22)), card_stats()) is None

    sheet = spreadsheet.sheet
    assert spreadsheet.created == [("Звонки", 100, 40)]
    assert len(spreadsheet.requests) == 2
    assert sheet.column(0) == call_stats.sheet_labels(NAMES)
    assert sheet.column(1)[:2] == ["22.12.2026", "вт"]
    assert sheet.column(2) == ["23.12.2026", "ср", "", 24, 21, 3, 88, 1, "", 7, 0,
                               "", 13, 0, 0, 4, 4, "0:26:11", "Р",
                               "", 8, 2, 0, 1, 3, "0:08:02", "?",
                               "", 0, 0, 0, 0, 0, "0:00:00", "О",
                               "24.12.2026 00:15"]
    # Выходной по графику — серые только его ячейки в колонке дня
    assert [sheet.colors.get((row, 2)) for row in (27, 28, 34)] == [call_stats.BLUE, call_stats.GREY,
                                                                    call_stats.GREY]
    assert sheet.colors[12, 2] == call_stats.WHITE
    assert [sheet.colors[row, 0] for row in (2, 8, 11, 19)] == [call_stats.BLUE] * 4


def test_write_days_same_column_on_recompute():
    spreadsheet = FakeSpreadsheet()
    write(spreadsheet, day_of(date(2026, 12, 22)), card_stats())
    changed = card_stats()
    changed.work_total = 30
    changed.managers[2].worked = True

    assert write(spreadsheet, changed, day_of(date(2026, 12, 24))) is None

    sheet = spreadsheet.sheet
    assert [sheet.values.get((0, c)) for c in range(1, 5)] == ["22.12.2026", "23.12.2026", "24.12.2026", None]
    assert sheet.values[3, 2] == 30
    assert sheet.colors[28, 2] == call_stats.WHITE
    assert not any("insertDimension" in request for request in spreadsheet.requests[2])


def test_write_days_inserts_earlier_day():
    spreadsheet = FakeSpreadsheet()
    write(spreadsheet, day_of(date(2026, 12, 30)), day_of(date(2027, 1, 2)))

    assert write(spreadsheet, day_of(date(2026, 12, 31)), day_of(date(2027, 1, 1))) is None
    assert write(spreadsheet, day_of(date(2026, 12, 1))) is None

    sheet = spreadsheet.sheet
    assert [sheet.values[0, c] for c in range(1, 6)] == [
        "01.12.2026", "30.12.2026", "31.12.2026", "01.01.2027", "02.01.2027"]
    assert sheet.column(0) == call_stats.sheet_labels(NAMES)


def test_write_days_adds_columns():
    spreadsheet = FakeSpreadsheet(FakeSheet(row_count=5, col_count=1))

    assert write(spreadsheet, card_stats()) is None
    assert spreadsheet.sheet.col_count == 2
    assert spreadsheet.sheet.row_count == 36


# Менеджер добавился позже: строки вставляются, старые данные не разъезжаются
def test_write_days_new_manager():
    spreadsheet = FakeSpreadsheet()
    write(spreadsheet, day_of(date(2026, 12, 22), card_stats().managers[:2]))
    before = spreadsheet.sheet.column(1)

    assert write(spreadsheet, card_stats()) is None

    sheet = spreadsheet.sheet
    assert sheet.column(0) == call_stats.sheet_labels(NAMES)
    old = sheet.column(1)
    assert old[:27] == before[:27]
    assert old[27:35] == [""] * 8
    assert old[35] == before[27] == "24.12.2026 00:15"


# Ушедший менеджер сохраняет строки и значения
def test_write_days_departed_manager():
    spreadsheet = FakeSpreadsheet()
    write(spreadsheet, card_stats())
    stats = card_stats()
    del stats.managers[1]

    assert write(spreadsheet, stats) is None
    assert spreadsheet.sheet.column(0) == call_stats.sheet_labels(NAMES)
    assert spreadsheet.sheet.values[20, 1] == 8


def test_write_days_migrates_wide_layout():
    sheet = FakeSheet(row_count=1000, col_count=25)
    sheet.set_rows([["", "", "6080"], ["Дата", "День недели", "Всего"], ["23.12.2026", "ср", 24]])
    sheet.colors = {(2, 19): call_stats.GREY}
    sheet.merged = True
    spreadsheet = FakeSpreadsheet(sheet)

    assert write(spreadsheet, card_stats()) is None

    assert not sheet.merged
    assert sheet.column(0) == call_stats.sheet_labels(NAMES)
    assert sheet.column(1)[0] == "23.12.2026"
    assert sheet.column(2) == []
    assert (2, 19) not in sheet.colors
    assert not any("insertDimension" in request for request in spreadsheet.requests[0])


def test_write_days_rules_not_duplicated():
    spreadsheet = FakeSpreadsheet()
    write(spreadsheet, card_stats())
    foreign = {"ranges": [{"sheetId": 5, "startRowIndex": 20}]}
    spreadsheet.sheet.rules.append(foreign)

    write(spreadsheet, card_stats())
    write(spreadsheet, card_stats())

    rules = spreadsheet.sheet.rules
    assert len(rules) == 4 and foreign in rules
    formulas = sorted(rule["booleanRule"]["condition"]["values"][0]["userEnteredValue"]
                      for rule in rules if rule is not foreign)
    assert formulas == ["=ISNUMBER(B7)*(B7<90)", "=ISNUMBER(B7)*(B7>=90)", "=ISNUMBER(B8)*(B8>0)"]


# Чужое содержимое листа не портим
def test_write_days_unknown_content():
    sheet = FakeSheet()
    sheet.set_rows([["Мои заметки"]])
    spreadsheet = FakeSpreadsheet(sheet)

    assert "не распознано" in write(spreadsheet, card_stats())
    assert spreadsheet.requests == []


def test_write_days_style_error_is_not_fatal():
    spreadsheet = FakeSpreadsheet()

    def broken(params=None):
        raise RuntimeError("квота")

    spreadsheet.fetch_sheet_metadata = broken

    assert write(spreadsheet, card_stats()) is None
    assert spreadsheet.sheet.column(1)[0] == "23.12.2026"


def test_write_days_error():
    def broken():
        raise RuntimeError("нет связи")

    assert write_days([card_stats()], COLLECTED, broken) == "RuntimeError: нет связи"


# ---------- База и конвейер ----------

def test_save_calls_upsert(products_session):
    call = parse_call(incoming("k1", 10, 0, "9000000001"))
    save_calls(products_session, [call, call])
    save_calls(products_session, [{**call, "status": "RECEIVED_BY_ABONENT", "extension": 207}])

    [record] = products_session.scalars(select(CallRecord)).all()
    assert (record.status, record.extension) == ("RECEIVED_BY_ABONENT", 207)


@pytest.fixture
def schedule(monkeypatch):
    marks = {"ИВАНОВ И.И.": ["9"] * 31, "ПЕТРОВ П.П.": ["9"] * 31, "СИДОРОВ С.С.": ["В"] * 31}
    monkeypatch.setattr(call_stats, "load_month_schedule", lambda year, month: marks)


def test_create_call_stats(products_session, schedule):
    periods = []
    # Пропуск предыдущего вечера получил перезвон в DAY
    calls = [incoming("prev", 20, 0, "9000000060", day=DAY - timedelta(days=1)),
             outgoing("back", 9, 30, "9000000060", 207), *sample_calls()]

    def fetcher(date_from, date_to):
        periods.append((date_from, date_to))
        return calls

    spreadsheet = FakeSpreadsheet()
    stats = create_call_stats(products_session, DAY, MANAGERS, fetcher=fetcher, opener=lambda: spreadsheet,
                              now=datetime(2026, 12, 24, 0, 15, tzinfo=OMSK))

    assert periods == [("2026-12-21T18:00:00.000Z", "2026-12-22T18:00:00.000Z"),
                       ("2026-12-22T18:00:00.000Z", "2026-12-23T18:00:00.000Z"),
                       ("2026-12-23T18:00:00.000Z", "2026-12-23T18:15:00.000Z")]
    assert (stats.work_total, stats.work_received, stats.sheets_error) == (8, 7, None)
    assert [m.worked for m in stats.managers] == [True, True, False]
    sheet = spreadsheet.sheet
    assert sheet.column(1)[:11] == ["22.12.2026", "вт", "", 0, 0, 0, "", 0, "", 1, 1]
    assert sheet.column(2)[0] == "23.12.2026"


def test_create_call_stats_without_schedule(products_session, monkeypatch):
    def broken(year, month):
        raise OSError("диск недоступен")

    monkeypatch.setattr(call_stats, "load_month_schedule", broken)

    stats = create_call_stats(products_session, DAY, MANAGERS, fetcher=lambda a, b: [],
                              opener=lambda: FakeSpreadsheet(), now=datetime(2026, 12, 24, 0, 15, tzinfo=OMSK))

    assert [m.worked for m in stats.managers] == [None, None, None]


def test_create_call_stats_bad_call(products_session):
    with pytest.raises(beeline.BeelineApiError):
        create_call_stats(products_session, DAY, MANAGERS, fetcher=lambda a, b: [{"keyId": "x"}],
                          now=datetime(2026, 12, 24, tzinfo=timezone.utc))


# ---------- Получение из API ----------

def fake_api(monkeypatch, pages):
    requests_made = []
    settings = SimpleNamespace(beeline_api_url="https://example.test/apis/portal/abonents/",
                               beeline_header_name="X-Test", beeline_token=SecretStr("test"))
    monkeypatch.setattr(beeline, "get_settings", lambda: settings)

    def fake_get(url, params, headers, timeout):
        requests_made.append((url, dict(params), timeout))
        body = pages(params["offset"])
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: body)

    monkeypatch.setattr(beeline.requests, "get", fake_get)
    return requests_made


def test_fetch_calls_pages(monkeypatch):
    def page(offset):
        calls = [{"keyId": str(i)} for i in range(offset, min(offset + 200, 2500))]
        return {"payload": {"type": "LOG", "totalCount": 2500, "records": calls}}

    made = fake_api(monkeypatch, page)

    assert len(beeline.fetch_calls("from", "to")) == 2500
    assert [params["offset"] for _, params, _ in made] == list(range(0, 2500, 200))
    assert made[0][0] == "https://example.test/napis/v3/statistics/recordsChart"
    assert made[0][1] == {"from": "from", "to": "to", "offset": 0, "limit": 200}
    assert made[0][2] == 60


def test_fetch_calls_prefers_calls_field(monkeypatch):
    payload = {"type": "LOG", "totalCount": 1, "other": [{"keyId": "other"}], "calls": [{"keyId": "call"}]}
    fake_api(monkeypatch, lambda offset: {"payload": payload})

    assert beeline.fetch_calls("from", "to") == [{"keyId": "call"}]


def test_fetch_calls_empty(monkeypatch):
    fake_api(monkeypatch, lambda offset: {"payload": {"type": "LOG", "totalCount": 0, "records": []}})

    assert beeline.fetch_calls("from", "to") == []


@pytest.mark.parametrize("body", [
    {"payload": {"type": "CHARTS", "totalCount": 200000}},
    {"type": "ERROR", "payload": {}},
    {"ts": "ERROR"},
    {"payload": {"type": "LOG", "totalCount": 5}},
    {"payload": {"type": "LOG"}},
    [],
])
def test_fetch_calls_bad_answer(monkeypatch, body):
    fake_api(monkeypatch, lambda offset: body)

    with pytest.raises(beeline.BeelineApiError):
        beeline.fetch_calls("from", "to")


# ---------- Повторы и разбиение по суткам ----------

# Ответы requests.get по очереди: исключение — бросается, число — HTTP-статус (200 — пустой журнал)
def flaky_api(monkeypatch, *answers):
    fake_api(monkeypatch, lambda offset: None)
    left, made, pauses = list(answers), [], []

    def fake_get(url, params, headers, timeout):
        made.append(dict(params))
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer

        def raise_for_status():
            if answer >= 400:
                raise requests.HTTPError(response=SimpleNamespace(status_code=answer))

        body = {"payload": {"type": "LOG", "totalCount": 0, "records": []}}
        return SimpleNamespace(raise_for_status=raise_for_status, json=lambda: body)

    monkeypatch.setattr(beeline.requests, "get", fake_get)
    monkeypatch.setattr(beeline, "sleep", pauses.append)
    return made, pauses


@pytest.mark.parametrize("failure", [requests.exceptions.SSLError("eof"), requests.Timeout("долго"),
                                     requests.exceptions.ChunkedEncodingError("обрыв"), 500])
def test_fetch_calls_retries(monkeypatch, failure):
    made, pauses = flaky_api(monkeypatch, failure, 200)

    assert beeline.fetch_calls("from", "to") == []
    assert len(made) == 2
    assert pauses == [5]


def test_fetch_calls_no_retry_on_403(monkeypatch):
    made, pauses = flaky_api(monkeypatch, 403)

    with pytest.raises(requests.HTTPError):
        beeline.fetch_calls("from", "to")
    assert (len(made), pauses) == (1, [])


@pytest.mark.parametrize("failure, error", [(requests.exceptions.SSLError("eof"), requests.exceptions.SSLError),
                                            (502, requests.HTTPError)])
def test_fetch_calls_gives_up(monkeypatch, failure, error):
    made, pauses = flaky_api(monkeypatch, failure, failure, failure)

    with pytest.raises(error):
        beeline.fetch_calls("from", "to")
    assert (len(made), pauses) == (3, [5, 15])


def test_fetch_by_days_skips_future(monkeypatch):
    periods = []

    call_stats.fetch_by_days(DAY, DAY + timedelta(days=2), datetime(2026, 12, 24, 0, 0, tzinfo=OMSK),
                             lambda a, b: periods.append((a, b)) or [])

    assert periods == [("2026-12-22T18:00:00.000Z", "2026-12-23T18:00:00.000Z")]


def test_create_call_stats_dedupes(products_session, monkeypatch):
    saved = []
    monkeypatch.setattr(call_stats, "load_month_schedule", lambda year, month: {})
    monkeypatch.setattr(call_stats, "save_calls", lambda session, calls: saved.extend(calls))

    create_call_stats(products_session, DAY, MANAGERS, fetcher=lambda a, b: [incoming("same", 10, 0, "9000000001")],
                      opener=lambda: FakeSpreadsheet(), now=datetime(2026, 12, 26, tzinfo=OMSK))

    assert [call["key_id"] for call in saved] == ["same"]
