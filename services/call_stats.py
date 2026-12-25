import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import CallRecord
from services import beeline
from services.beeline import BeelineApiError, fetch_calls
from services.photo_stats import cell, error_text, open_spreadsheet, surname
from services.schedule import load_month_schedule, status_for_day

# Статистика звонков call-центра за день: звонки из Билайна → база → расчёт → Google Sheets (лист «Звонки»).
# Сверху — чистые функции (тестируются без сети и базы), ниже — база, таблица и конвейер.

logger = logging.getLogger(__name__)

OMSK = timezone(timedelta(hours=6))
# Многоканальный номер call-центра: inboundPhone оканчивается на эти цифры
CALLCENTER_INBOUND_SUFFIX = "6080"
# Часы работы по дням недели (0 — понедельник), по Омску
WORK_HOURS = {
    0: (time(9), time(19)),
    1: (time(9), time(19)),
    2: (time(9), time(16)),
    3: (time(9), time(19)),
    4: (time(9), time(19)),
    5: (time(10), time(17)),
    6: (time(10), time(15)),
}
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")

RECEIVED = "RECEIVED_BY_ABONENT"
PLACED = "PLACED"

SHEET_NAME = "Звонки"
NEW_SHEET_ROWS = 100
NEW_SHEET_COLUMNS = 40
# Лист «Звонки» транспонирован: в колонке A показатели, дальше по колонке на день (по возрастанию даты).
# Строка 1 — дата ДД.ММ.ГГГГ, строка 2 — день недели
HEADER_ROWS = 2
CORNER = "Показатель"
COMMON_LABELS = [CORNER, "День недели", "6080 · рабочее время", "Всего", "Принято", "Пропущено", "% принятых",
                 "Без перезвона", "Вне рабочего времени", "Звонков", "Перезвонили"]
# Номера строк с нуля
SECTION_ROWS = (2, 8)
PERCENT_ROW = 6
LOST_ROW = 7
# Блок менеджера: строка с фамилией и эти строки под ней
MANAGER_LABELS = ["Принял с 6080", "Прямые принято", "Прямые пропущено", "Исходящие дозвонился",
                  "Исходящие всего", "Время разговоров", "График"]
MANAGER_BLOCK = len(MANAGER_LABELS) + 1
COLLECTED_TITLE = "Время сбора"
GREY = {"red": 0.85, "green": 0.85, "blue": 0.85}
WHITE = {"red": 1, "green": 1, "blue": 1}
BLUE = {"red": 0.8, "green": 0.89, "blue": 0.98}
GREEN = {"red": 0.72, "green": 0.88, "blue": 0.72}
YELLOW = {"red": 1, "green": 0.93, "blue": 0.6}
RED = {"red": 0.96, "green": 0.7, "blue": 0.7}


# ---------- Разбор звонка ----------

# Звонок из JSON Билайна → поля таблицы call_records
def parse_call(raw: dict) -> dict:
    direction = raw["direction"]
    source = raw.get("from") or {}
    target = raw.get("to") or {}
    inbound = raw.get("inboundPhone") or ""
    received_by = raw.get("receivedByAbonents") or []
    if direction == "OUT":
        client, abonent = target.get("phone"), source.get("abonent")
    else:
        client = source.get("phone")
        # Прямой звонок — участник в to.abonent; на общий номер — тот, кто принял последним (первый в списке)
        multichannel = inbound.endswith(CALLCENTER_INBOUND_SUFFIX)
        abonent = None if multichannel else target.get("abonent")
        if not abonent and received_by:
            abonent = received_by[0]
    extension = (abonent or {}).get("extension")
    moment = datetime.fromtimestamp(raw["startTime"] / 1000, timezone.utc)
    return {
        "key_id": raw["keyId"],
        "start_time": moment.replace(tzinfo=None),
        "direction": direction,
        "status": raw.get("status") or "",
        "inbound_phone": inbound,
        "client_phone": client or "",
        "extension": int(extension) if extension is not None else None,
        "duration_ms": int(raw.get("duration") or 0),
        "is_internal": bool(raw.get("isInternalCall")),
    }


# ---------- Время ----------

# Время для API: "2026-12-23T18:00:00.000Z"
def api_time(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


# Начало и конец (не включительно) суток по Омску
def day_bounds(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(), OMSK)
    return start, start + timedelta(days=1)


# Время из базы (UTC без пояса) → омское
def to_omsk(moment: datetime) -> datetime:
    return moment.replace(tzinfo=timezone.utc).astimezone(OMSK)


# Рабочее ли время: moment — время по Омску, weekday — день недели (0 — понедельник)
def is_work_time(moment: time, weekday: int) -> bool:
    start, end = WORK_HOURS[weekday]
    return start <= moment < end


# До какого момента ждём перезвон: закрытие следующего дня после пропуска
def callback_deadline(missed_at: datetime) -> datetime:
    next_day = missed_at.astimezone(OMSK).date() + timedelta(days=1)
    return datetime.combine(next_day, WORK_HOURS[next_day.weekday()][1], OMSK)


# ---------- Расчёт ----------

@dataclass(frozen=True)
class MissedCall:
    time: str
    last_digits: str


@dataclass
class ManagerDay:
    name: str
    shortnumber: int
    # Работал по графику; None — неизвестно
    worked: bool | None = None
    accepted_6080: int = 0
    direct_received: int = 0
    direct_missed: int = 0
    outgoing_placed: int = 0
    outgoing_total: int = 0
    talk_ms: int = 0

    @property
    def talk_seconds(self) -> int:
        return (self.talk_ms + 500) // 1000

    @property
    def has_calls(self) -> bool:
        return bool(self.accepted_6080 or self.direct_received or self.direct_missed or self.outgoing_total)


@dataclass
class DayCallStats:
    day: date
    work_total: int = 0
    work_received: int = 0
    off_total: int = 0
    off_received: int = 0
    off_missed_numbers: int = 0
    off_called_back: int = 0
    no_callback: list[MissedCall] = field(default_factory=list)
    managers: list[ManagerDay] = field(default_factory=list)
    sheets_error: str | None = None
    # Срок перезвона ещё не вышел — числа по перезвонам предварительные
    provisional: bool = False

    @property
    def work_missed(self) -> int:
        return self.work_total - self.work_received

    @property
    def off_missed(self) -> int:
        return self.off_total - self.off_received

    # Доля принятых в рабочее время, целое (половина — вверх); None — звонков не было
    @property
    def work_percent(self) -> int | None:
        if not self.work_total:
            return None
        return (self.work_received * 200 + self.work_total) // (self.work_total * 2)


# Номер для сравнения: последние 10 цифр (+7, 7 и 8 в начале не различаем)
def phone_key(phone: str) -> str:
    return "".join(char for char in phone if char.isdigit())[-10:]


def is_multichannel(record) -> bool:
    return record.direction == "INB" and record.inbound_phone.endswith(CALLCENTER_INBOUND_SUFFIX)


# Удачный контакт с клиентом: дозвонились сами или он дозвонился нам
def is_contact(record) -> bool:
    return record.status == (PLACED if record.direction == "OUT" else RECEIVED)


# Был ли успешный контакт после пропуска и до закрытия следующего дня
def has_callback(missed, contacts: Iterable) -> bool:
    key = phone_key(missed.client_phone)
    if not key:
        return False
    deadline = callback_deadline(to_omsk(missed.start_time))
    return any(phone_key(record.client_phone) == key and record.start_time > missed.start_time
               and to_omsk(record.start_time) < deadline for record in contacts)


# Статистика дня day. records — звонки этого и следующего дня (следующий нужен для перезвонов),
# managers — сотрудники call-центра (shortname, shortnumber), worked — короткое ФИО → работал ли по графику
def day_stats(day: date, records: Iterable, managers: Iterable, worked: dict[str, bool | None]) -> DayCallStats:
    records = sorted((r for r in records if not r.is_internal), key=lambda r: r.start_time)
    contacts = [r for r in records if is_contact(r)]
    stats = DayCallStats(day, managers=[ManagerDay(m.shortname, m.shortnumber, worked.get(m.shortname))
                                        for m in managers])
    by_extension = {m.shortnumber: m for m in stats.managers}
    # Номер → первый пропуск без перезвона (скрытые номера считаем каждый отдельно)
    lost: dict[str, object] = {}
    off_missed: set[str] = set()
    off_lost: set[str] = set()

    for record in records:
        local = to_omsk(record.start_time)
        if local.date() != day:
            continue
        manager = by_extension.get(record.extension)
        received = record.status == RECEIVED
        if record.direction == "OUT":
            if manager:
                manager.outgoing_total += 1
                if record.status == PLACED:
                    manager.outgoing_placed += 1
                    manager.talk_ms += record.duration_ms
            continue
        if manager and received:
            manager.talk_ms += record.duration_ms
        if not is_multichannel(record):
            if manager:
                if received:
                    manager.direct_received += 1
                else:
                    manager.direct_missed += 1
            continue
        in_work = is_work_time(local.time(), local.weekday())
        if in_work:
            stats.work_total += 1
            stats.work_received += received
        else:
            stats.off_total += 1
            stats.off_received += received
        if received:
            if manager:
                manager.accepted_6080 += 1
            continue
        key = phone_key(record.client_phone) or record.key_id
        called_back = has_callback(record, contacts)
        if not called_back:
            lost.setdefault(key, record)
        if not in_work:
            off_missed.add(key)
            if not called_back:
                off_lost.add(key)

    stats.off_missed_numbers = len(off_missed)
    stats.off_called_back = len(off_missed - off_lost)
    stats.no_callback = [MissedCall(f"{to_omsk(r.start_time):%H:%M}", phone_key(r.client_phone)[-4:] or "????")
                         for r in sorted(lost.values(), key=lambda r: r.start_time)]
    return stats


# ---------- Карточка и строка таблицы ----------

# Время разговоров «Ч:ММ:СС»
def talk_text(seconds: int) -> str:
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


# Отметка графика: «Р», «О» или «?»
def schedule_mark(worked: bool | None) -> str:
    return {True: "Р", False: "О", None: "?"}[worked]


# Карточка для Telegram
def card_text(stats: DayCallStats) -> str:
    percent = "" if stats.work_percent is None else f" ({stats.work_percent}%)"
    pending = " (пока)" if stats.provisional else ""
    lost = f"Без перезвона{pending}: {len(stats.no_callback)}"
    if stats.no_callback:
        shown = ", ".join(f"{item.time} …{item.last_digits}" for item in stats.no_callback[:10])
        rest = len(stats.no_callback) - 10
        lost += f" — {shown}" + (f" …и ещё {rest}" if rest > 0 else "")
    lines = [f"📞 Звонки 6080 за {stats.day:%d.%m.%Y} ({WEEKDAYS[stats.day.weekday()]})",
             f"В рабочее время: {stats.work_total} · принято {stats.work_received}{percent} · "
             f"пропущено {stats.work_missed}",
             lost,
             f"Вне рабочего времени: {stats.off_total} · перезвонили {stats.off_called_back} "
             f"из {stats.off_missed_numbers}{pending}",
             ""]
    labelled = False
    for manager in stats.managers:
        name = manager.name.split()[0] if manager.name.split() else str(manager.shortnumber)
        if manager.worked is False and not manager.has_calls:
            lines.append(f"{name} — выходной")
            continue
        # Подписи — только в первой строке с цифрами
        accepted = f"{manager.accepted_6080}" + ("" if labelled else " с 6080")
        outgoing = ("" if labelled else "исходящих ") + f"{manager.outgoing_placed}/{manager.outgoing_total}"
        labelled = True
        line = f"{name} — {accepted} · {outgoing} · {talk_text(manager.talk_seconds)}"
        if manager.worked is False:
            line += " · выходной по графику"
        lines.append(line)
    if stats.sheets_error:
        lines.append(f"⚠️ Google Sheets не обновлён ({stats.sheets_error})")
    return "\n".join(lines)


# ---------- Раскладка листа ----------

# Фамилии блоков менеджеров по колонке A; None — содержимое листа не наше
def read_titles(column_a: list[str]) -> list[str] | None:
    if column_a[:len(COMMON_LABELS)] != COMMON_LABELS:
        return None
    titles = []
    row = len(COMMON_LABELS)
    while row < len(column_a):
        if column_a[row] == COLLECTED_TITLE:
            return titles
        block = column_a[row:row + MANAGER_BLOCK]
        if not block[0] or block[1:] != MANAGER_LABELS:
            return None
        titles.append(block[0])
        row += MANAGER_BLOCK
    return None


# Номер строки (с нуля) с фамилией для блока номер index
def title_row(index: int) -> int:
    return len(COMMON_LABELS) + index * MANAGER_BLOCK


# Блоки листа: те, что уже есть (в своём порядке), плюс новые менеджеры в конце.
# Возвращает заголовки блоков и номер строки заголовка для каждого из managers.
# Блок называется фамилией; если она занята однофамильцем — коротким ФИО
def layout_managers(existing: list[str], managers: list[ManagerDay]) -> tuple[list[str], list[int]]:
    titles = list(existing)
    lowered = [title.lower() for title in titles]
    found: dict[int, int] = {}
    # Сначала точные совпадения по ФИО, потом по фамилии
    for key in (lambda m: m.name.lower(), lambda m: surname(m.name) or str(m.shortnumber)):
        for number, manager in enumerate(managers):
            if number in found:
                continue
            free = [i for i, title in enumerate(lowered) if title == key(manager) and i not in found.values()]
            if free:
                found[number] = free[0]
    for number, manager in enumerate(managers):
        if number not in found:
            parts = manager.name.split()
            title = parts[0] if parts else str(manager.shortnumber)
            if title.lower() in lowered:
                title = manager.name
            found[number] = len(titles)
            titles.append(title)
            lowered.append(title.lower())
    return titles, [title_row(found[number]) for number in range(len(managers))]


# Колонка A целиком
def sheet_labels(titles: list[str]) -> list[str]:
    labels = list(COMMON_LABELS)
    for title in titles:
        labels += [title, *MANAGER_LABELS]
    return [*labels, COLLECTED_TITLE]


def parse_day(text: str) -> date | None:
    try:
        return datetime.strptime(text, "%d.%m.%Y").date()
    except ValueError:
        return None


# Добавить в строку 1 отсутствующие дни, сохраняя порядок дат. Возвращает новую строку и номера колонок (с нуля),
# которые нужно вставить перед более поздними датами; остальные новые дни встают в конец
def add_day_columns(header: list[str], days: list[date]) -> tuple[list[str], list[int]]:
    header = list(header) or [CORNER]
    inserts = []
    for day in sorted(days):
        label = f"{day:%d.%m.%Y}"
        if label in header[1:]:
            continue
        later = next((i for i in range(1, len(header)) if (parse_day(header[i]) or date.min) > day), None)
        if later is None:
            header.append(label)
        else:
            header.insert(later, label)
            inserts.append(later)
    return header, inserts


# Значения колонки дня кусками (первая строка, значения). Строки ушедших менеджеров не трогаем
def day_cells(stats: DayCallStats, collected: datetime, title_rows: list[int],
              collected_row: int) -> list[tuple[int, list]]:
    common = [f"{stats.day:%d.%m.%Y}", WEEKDAYS[stats.day.weekday()], None, stats.work_total, stats.work_received,
              stats.work_missed, stats.work_percent, len(stats.no_callback), None, stats.off_total,
              stats.off_called_back]
    cells = [(0, common)]
    for row, m in zip(title_rows, stats.managers):
        cells.append((row + 1, [m.accepted_6080, m.direct_received, m.direct_missed, m.outgoing_placed,
                                m.outgoing_total, talk_text(m.talk_seconds), schedule_mark(m.worked)]))
    return [*cells, (collected_row, [f"{collected:%d.%m.%Y %H:%M}"])]


# ---------- Запросы Sheets API ----------
# Диапазоны задаём номерами, а не A1-адресами: gspread спотыкается о кириллическое имя листа

def grid_range(sheet_id: int, rows: tuple[int, int], columns: tuple[int, int]) -> dict:
    return {"sheetId": sheet_id, "startRowIndex": rows[0], "endRowIndex": rows[1],
            "startColumnIndex": columns[0], "endColumnIndex": columns[1]}


# Значения столбиком начиная с (row, column). Пишутся как есть: строка остаётся строкой; None — пустая ячейка
def values_request(sheet_id: int, row: int, column: int, values: list) -> dict:
    cells = []
    for value in values:
        if value is None:
            cells.append({"values": [{}]})
        else:
            kind = "numberValue" if isinstance(value, int) else "stringValue"
            cells.append({"values": [{"userEnteredValue": {kind: value}}]})
    return {"updateCells": {"start": {"sheetId": sheet_id, "rowIndex": row, "columnIndex": column},
                            "rows": cells, "fields": "userEnteredValue"}}


def insert_request(sheet_id: int, dimension: str, start: int, count: int) -> dict:
    return {"insertDimension": {"range": {"sheetId": sheet_id, "dimension": dimension,
                                          "startIndex": start, "endIndex": start + count},
                                "inheritFromBefore": False}}


def append_request(sheet_id: int, dimension: str, count: int) -> dict:
    return {"appendDimension": {"sheetId": sheet_id, "dimension": dimension, "length": count}}


def format_request(grid: dict, cell_format: dict, fields: str) -> dict:
    return {"repeatCell": {"range": grid, "cell": {"userEnteredFormat": cell_format}, "fields": fields}}


# Фон ячеек менеджеров в колонке дня: серый — выходной по графику, иначе белый
def fill_requests(sheet_id: int, column: int, title_rows: list[int], managers: list[ManagerDay]) -> list[dict]:
    return [format_request(grid_range(sheet_id, (row + 1, row + MANAGER_BLOCK), (column, column + 1)),
                           {"backgroundColor": GREY if m.worked is False else WHITE},
                           "userEnteredFormat.backgroundColor")
            for row, m in zip(title_rows, managers)]


# Правило условного форматирования на строку, начиная с колонки B. В формуле нет разделителей аргументов —
# она не зависит от локали таблицы; пустые ячейки не красятся
def rule_request(sheet_id: int, row: int, condition: str, color: dict) -> dict:
    ref = f"B{row + 1}"
    formula = f"=ISNUMBER({ref})*({ref}{condition})"
    return {"addConditionalFormatRule": {"index": 0, "rule": {
        "ranges": [{"sheetId": sheet_id, "startRowIndex": row, "endRowIndex": row + 1, "startColumnIndex": 1}],
        "booleanRule": {"condition": {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": formula}]},
                        "format": {"backgroundColor": color}}}}}


# Номера наших правил на листе (по их строкам), с конца — чтобы удалять по очереди
def own_rules(metadata: dict, sheet_id: int) -> list[int]:
    for sheet in metadata.get("sheets", []):
        if sheet.get("properties", {}).get("sheetId", 0) == sheet_id:
            rules = sheet.get("conditionalFormats", [])
            return [i for i in reversed(range(len(rules)))
                    if rules[i]["ranges"][0].get("startRowIndex") in (PERCENT_ROW, LOST_ROW)]
    return []


# Оформление листа; повторный вызов даёт тот же результат (свои правила сначала удаляются)
def style_requests(sheet_id: int, titles: list[str], used_columns: int, columns: int,
                   old_rules: list[int]) -> list[dict]:
    requests = [{"deleteConditionalFormatRule": {"sheetId": sheet_id, "index": index}} for index in old_rules]
    requests.append({"updateSheetProperties": {
        "properties": {"sheetId": sheet_id,
                       "gridProperties": {"frozenRowCount": HEADER_ROWS, "frozenColumnCount": 1}},
        "fields": "gridProperties.frozenRowCount,gridProperties.frozenColumnCount"}})
    for start, end, width in ((0, 1, 230), (1, columns, 85)):
        requests.append({"updateDimensionProperties": {
            "range": {"sheetId": sheet_id, "dimension": "COLUMNS", "startIndex": start, "endIndex": end},
            "properties": {"pixelSize": width}, "fields": "pixelSize"}})
    requests.append(format_request(grid_range(sheet_id, (0, HEADER_ROWS), (0, used_columns)),
                                   {"textFormat": {"bold": True}}, "userEnteredFormat.textFormat.bold"))
    for row in [*SECTION_ROWS, *(title_row(i) for i in range(len(titles)))]:
        requests.append(format_request(grid_range(sheet_id, (row, row + 1), (0, used_columns)),
                                       {"backgroundColor": BLUE, "textFormat": {"bold": True}},
                                       "userEnteredFormat.backgroundColor,userEnteredFormat.textFormat.bold"))
    requests += [rule_request(sheet_id, PERCENT_ROW, ">=90", GREEN),
                 rule_request(sheet_id, PERCENT_ROW, "<90", YELLOW),
                 rule_request(sheet_id, LOST_ROW, ">0", RED)]
    return requests


# ---------- Google Sheets ----------

# Лист «Звонки»; нет — создаётся
def get_or_create_sheet(spreadsheet):
    for sheet in spreadsheet.worksheets():
        if sheet.title == SHEET_NAME:
            return sheet
    return spreadsheet.add_worksheet(title=SHEET_NAME, rows=NEW_SHEET_ROWS, cols=NEW_SHEET_COLUMNS)


# Записать дни в таблицу (колонка даты перезаписывается). Возвращает причину ошибки или None.
# Вставка строк и колонок и значения идут одним batch_update — либо всё, либо ничего; оформление — вторым,
# если оно не легло — только предупреждение. Лист в старом широком виде очищается и строится заново
# (данные пересчитываются из базы)
def write_days(days: list[DayCallStats], collected: datetime, opener: Callable | None = None) -> str | None:
    try:
        spreadsheet = (opener or open_spreadsheet)()
        sheet = get_or_create_sheet(spreadsheet)
        first_column, top = sheet.batch_get(["A:A", f"1:{HEADER_ROWS}"])
        column_a = [cell(first_column, i) for i in range(len(first_column))]
        header = list(top[0]) if top else []
        requests = []
        old_layout = cell(top, 1, 0) == "Дата" and cell(top, 1, 1) == "День недели"
        if old_layout:
            requests += [{"unmergeCells": {"range": {"sheetId": sheet.id}}},
                         {"updateCells": {"range": {"sheetId": sheet.id},
                                          "fields": "userEnteredValue,userEnteredFormat"}}]
        if old_layout or not (any(column_a) or any(any(row) for row in top)):
            existing, header = [], []
        else:
            existing = read_titles(column_a)
            if existing is None:
                raise ValueError(f"содержимое листа «{SHEET_NAME}» не распознано — переименуйте лист, "
                                 "новый создастся сам")
        managers = days[0].managers
        titles, title_rows = layout_managers(existing, managers)
        labels = sheet_labels(titles)

        rows, columns = sheet.row_count, sheet.col_count
        added = (len(titles) - len(existing)) * MANAGER_BLOCK
        # На готовом листе строки новых менеджеров вставляем перед «Время сбора», чтобы данные не разъехались
        if header and added:
            requests.append(insert_request(sheet.id, "ROWS", title_row(len(existing)), added))
            rows += added
        if len(labels) > rows:
            requests.append(append_request(sheet.id, "ROWS", len(labels) - rows))
        header, inserts = add_day_columns(header, [stats.day for stats in days])
        requests += [insert_request(sheet.id, "COLUMNS", index, 1) for index in inserts]
        columns += len(inserts)
        if len(header) > columns:
            requests.append(append_request(sheet.id, "COLUMNS", len(header) - columns))
            columns = len(header)

        requests.append(values_request(sheet.id, 0, 0, labels))
        day_columns = [header.index(f"{stats.day:%d.%m.%Y}") for stats in days]
        for column, stats in zip(day_columns, days):
            requests += [values_request(sheet.id, row, column, values)
                         for row, values in day_cells(stats, collected, title_rows, len(labels) - 1)]
        spreadsheet.batch_update({"requests": requests})
    except Exception as e:
        reason = error_text(e)
        logger.warning(f"Google Sheets (звонки): не записано: {reason}")
        return reason
    try:
        metadata = spreadsheet.fetch_sheet_metadata(params={"fields": "sheets(properties.sheetId,conditionalFormats)"})
        requests = style_requests(sheet.id, titles, len(header), columns, own_rules(metadata, sheet.id))
        for column, stats in zip(day_columns, days):
            requests += fill_requests(sheet.id, column, title_rows, stats.managers)
        spreadsheet.batch_update({"requests": requests})
    except Exception as e:
        logger.warning(f"Google Sheets (звонки): оформление не задано: {error_text(e)}")
    return None


# ---------- База ----------

# Запись звонков: по key_id обновляем существующие, остальные добавляем
def save_calls(session: Session, calls: Iterable[dict]) -> None:
    by_key = {call["key_id"]: call for call in calls}
    keys = list(by_key)
    existing = {}
    for start in range(0, len(keys), 500):
        query = select(CallRecord).where(CallRecord.key_id.in_(keys[start:start + 500]))
        existing.update({record.key_id: record for record in session.scalars(query)})
    for key, call in by_key.items():
        record = existing.get(key)
        if record is None:
            session.add(CallRecord(**call))
        else:
            for name, value in call.items():
                setattr(record, name, value)
    session.commit()


# Звонки из базы с начала суток first до конца суток last (по Омску)
def load_calls(session: Session, first: date, last: date) -> list[CallRecord]:
    start = day_bounds(first)[0].astimezone(timezone.utc).replace(tzinfo=None)
    end = day_bounds(last)[1].astimezone(timezone.utc).replace(tzinfo=None)
    query = select(CallRecord).where(CallRecord.start_time >= start, CallRecord.start_time < end)
    return list(session.scalars(query.order_by(CallRecord.start_time)))


# ---------- Конвейер ----------

# Звонки за дни first … last (по Омску), но не позже now: по запросу на каждые сутки — на большом периоде
# Билайн обрывает соединение
def fetch_by_days(first: date, last: date, now: datetime, fetcher: Callable) -> list[dict]:
    calls: list[dict] = []
    day = first
    while day <= last:
        start, end = day_bounds(day)
        if start >= now:
            break
        if day > first:
            beeline.sleep(beeline.REQUEST_PAUSE)
        calls += fetcher(api_time(start), api_time(min(end, now)))
        day += timedelta(days=1)
    return calls

# Кто работал в этот день по графику. График не читается или человека в нём нет — None (неизвестно)
def worked_on(day: date, managers: Iterable) -> dict[str, bool | None]:
    result: dict[str, bool | None] = {m.shortname: None for m in managers}
    try:
        schedule = load_month_schedule(day.year, day.month)
    except Exception as e:
        logger.warning(f"График за {day:%m.%Y} недоступен: {error_text(e)}")
        return result
    for name in result:
        try:
            status = status_for_day(schedule, name, day.day)
        except IndexError:
            status = None
        if status is None:
            logger.warning(f"{name}: нет отметки в графике за {day:%d.%m.%Y}")
        else:
            result[name] = status == "ONLINE"
    return result


# Статистика за день: звонки из Билайна → база → расчёт → Google Sheets. Заодно пересчитывается предыдущий
# день (его вечерние пропуски могли получить перезвон). managers — сотрудники call-центра
def create_call_stats(session: Session, day: date, managers: list, fetcher: Callable | None = None,
                      opener: Callable | None = None, now: datetime | None = None) -> DayCallStats:
    now = now or datetime.now(OMSK)
    previous, following = day - timedelta(days=1), day + timedelta(days=1)
    # Три дня (D−1 … D+1), но не позже текущего момента
    raw_calls = fetch_by_days(previous, following, now, fetcher or fetch_calls)
    try:
        # Звонок на границе суток может прийти дважды — оставляем один по key_id
        calls = list({call["key_id"]: call for call in map(parse_call, raw_calls)}.values())
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        raise BeelineApiError(f"не удалось разобрать звонок: {type(e).__name__}") from e
    save_calls(session, calls)

    days = [day_stats(current, load_calls(session, current, current + timedelta(days=1)), managers,
                      worked_on(current, managers))
            for current in (previous, day)]
    stats = days[-1]
    # Пропуски дня ждут перезвона до закрытия следующего дня
    stats.provisional = now < callback_deadline(day_bounds(day)[0])
    stats.sheets_error = write_days(days, now.astimezone(OMSK), opener)
    logger.info(f"Звонки за {day:%d.%m.%Y}: в рабочее время {stats.work_total}, принято {stats.work_received}, "
                f"без перезвона {len(stats.no_callback)}")
    return stats
