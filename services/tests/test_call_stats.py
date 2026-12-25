from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from database.models import CallRecord
from services import beeline, call_stats
from services.call_stats import (OMSK, DayCallStats, ManagerDay, MissedCall, api_time, card_text, create_call_stats,
                                 day_bounds, day_stats, find_row, header_rows, is_work_time, parse_call, save_calls,
                                 sheet_row, talk_text, write_days)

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


def test_sheet_row():
    row = sheet_row(card_stats(), datetime(2026, 12, 24, 0, 15))

    assert row == ["23.12.2026", "ср", 24, 21, 3, 88, 1, 7, 0,
                   13, "0/0", "4/4", "0:26:11", "Р",
                   8, "2/0", "1/3", "0:08:02", "?",
                   0, "0/0", "0/0", "0:00:00", "О",
                   "24.12.2026 00:15"]
    assert [len(r) for r in header_rows(card_stats().managers)] == [len(row), len(row)]


def test_find_row():
    column = [[""], ["Дата"], ["22.12.2026"], ["23.12.2026"]]

    assert find_row(column, DAY) == 4
    assert find_row(column, NEXT) == 5
    assert find_row([], DAY) == 3


# ---------- Google Sheets ----------

class FakeSheet:
    title = "Звонки"
    id = 5

    def __init__(self, column_a=(), header=(), row_count=1000):
        self.values = [list(column_a), list(header)]
        self.row_count = row_count
        self.updates = []
        self.added_rows = 0

    def batch_get(self, ranges):
        assert ranges == ["A:A", "1:2"]
        return self.values

    def add_rows(self, count):
        self.added_rows += count

    # Как gspread: дописывает имя листа в переданные словари
    def batch_update(self, data, value_input_option=None):
        assert value_input_option == "RAW"
        self.updates.append([dict(item) for item in data])
        for item in data:
            item["range"] = f"'Звонки'!{item['range']}"


class FakeSpreadsheet:
    def __init__(self, sheet=None):
        self.sheet = sheet
        self.created = []
        self.formats = []

    def worksheets(self):
        return [SimpleNamespace(title="Фотографии"), *([self.sheet] if self.sheet else [])]

    def add_worksheet(self, title, rows, cols):
        self.created.append((title, rows, cols))
        self.sheet = FakeSheet()
        return self.sheet

    def batch_update(self, body):
        self.formats.append(body)


COLLECTED = datetime(2026, 12, 24, 0, 15)


def test_write_days_creates_sheet():
    spreadsheet = FakeSpreadsheet()
    previous = card_stats()
    previous.day = date(2026, 12, 22)

    assert write_days([previous, card_stats()], COLLECTED, lambda: spreadsheet) is None

    assert spreadsheet.created == [("Звонки", 1000, 25)]
    [updates] = spreadsheet.sheet.updates
    assert [item["range"] for item in updates] == ["A1:Y2", "A3:Y3", "A4:Y4"]
    assert updates[2]["values"][0][0] == "23.12.2026"
    requests = spreadsheet.formats[0]["requests"]
    assert len(requests) == 6
    grey = requests[2]["repeatCell"]
    assert grey["range"] == {"sheetId": 5, "startRowIndex": 2, "endRowIndex": 3,
                             "startColumnIndex": 19, "endColumnIndex": 24}
    assert grey["cell"]["userEnteredFormat"]["backgroundColor"] == call_stats.GREY


def test_write_days_rewrites_row():
    header = header_rows(card_stats().managers)
    sheet = FakeSheet([[""], ["Дата"], ["23.12.2026"], ["24.12.2026"]], [header[0][:-1], header[1]], row_count=4)

    assert write_days([card_stats()], COLLECTED, lambda: FakeSpreadsheet(sheet)) is None
    assert [item["range"] for item in sheet.updates[0]] == ["A3:Y3"]
    assert sheet.added_rows == 0


def test_write_days_adds_rows():
    sheet = FakeSheet(row_count=2)

    assert write_days([card_stats()], COLLECTED, lambda: FakeSpreadsheet(sheet)) is None
    assert sheet.added_rows == 101


# Состав менеджеров изменился — таблицу не портим
def test_write_days_other_managers():
    header = header_rows(card_stats().managers[:2])
    sheet = FakeSheet([[""], ["Дата"]], header)

    reason = write_days([card_stats()], COLLECTED, lambda: FakeSpreadsheet(sheet))

    assert "не совпадает" in reason
    assert sheet.updates == []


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

    assert periods == [("2026-12-21T18:00:00.000Z", "2026-12-23T18:15:00.000Z")]
    assert (stats.work_total, stats.work_received, stats.sheets_error) == (8, 7, None)
    assert [m.worked for m in stats.managers] == [True, True, False]
    _, previous_row, day_row = spreadsheet.sheet.updates[0]
    assert previous_row["values"][0][:9] == ["22.12.2026", "вт", 0, 0, 0, "", 0, 1, 1]
    assert day_row["values"][0][0] == "23.12.2026"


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
        calls = [{"keyId": str(i)} for i in range(offset, min(offset + 1000, 2500))]
        return {"payload": {"type": "LOG", "totalCount": 2500, "records": calls}}

    made = fake_api(monkeypatch, page)

    assert len(beeline.fetch_calls("from", "to")) == 2500
    assert [params["offset"] for _, params, _ in made] == [0, 1000, 2000]
    assert made[0][0] == "https://example.test/napis/v3/statistics/recordsChart"
    assert made[0][1] == {"from": "from", "to": "to", "offset": 0, "limit": 1000}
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
