import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import CallRecord
from services.beeline import BeelineApiError, fetch_calls
from services.photo_stats import cell, column_letter, error_text, open_spreadsheet, surname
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
NEW_SHEET_ROWS = 1000
HEADER_ROWS = 2
# Колонки до блоков менеджеров: A–I
COMMON_TITLES = ["Дата", "День недели", "Всего", "Принято", "Пропущено", "% принятых", "Без перезвона",
                 "Звонков", "Перезвонили"]
MANAGER_TITLES = ["Принял с 6080", "Прямые принято/пропущено", "Исходящие дозвонился/всего",
                  "Время разговоров", "График"]
COLLECTED_TITLE = "Время сбора"
GREY = {"red": 0.85, "green": 0.85, "blue": 0.85}
WHITE = {"red": 1, "green": 1, "blue": 1}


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


# Двухстрочная шапка листа
def header_rows(managers: list[ManagerDay]) -> list[list[str]]:
    groups = ["", "", "6080", "", "", "", "", "Вне рабочего времени", ""]
    titles = list(COMMON_TITLES)
    for manager in managers:
        name = manager.name.split()[0] if manager.name.split() else str(manager.shortnumber)
        groups += [name, *[""] * (len(MANAGER_TITLES) - 1)]
        titles += MANAGER_TITLES
    return [[*groups, ""], [*titles, COLLECTED_TITLE]]


# Строка таблицы за день
def sheet_row(stats: DayCallStats, collected: datetime) -> list:
    row = [f"{stats.day:%d.%m.%Y}", WEEKDAYS[stats.day.weekday()], stats.work_total, stats.work_received,
           stats.work_missed, "" if stats.work_percent is None else stats.work_percent, len(stats.no_callback),
           stats.off_total, stats.off_called_back]
    for m in stats.managers:
        row += [m.accepted_6080, f"{m.direct_received}/{m.direct_missed}",
                f"{m.outgoing_placed}/{m.outgoing_total}", talk_text(m.talk_seconds), schedule_mark(m.worked)]
    return [*row, f"{collected:%d.%m.%Y %H:%M}"]


# Номер строки даты по колонке A; даты нет — первая свободная после шапки
def find_row(column_a: list, day: date) -> int:
    label = f"{day:%d.%m.%Y}"
    for index in range(HEADER_ROWS, len(column_a)):
        if cell(column_a, index) == label:
            return index + 1
    return max(HEADER_ROWS, len(column_a)) + 1


# Шапка листа соответствует текущему составу менеджеров: фамилии на местах блоков и колонка времени в конце
def header_matches(existing: list, expected: list[list[str]], managers: int) -> bool:
    first = len(COMMON_TITLES)
    width = len(MANAGER_TITLES)
    last = first + width * managers
    if len(existing) < HEADER_ROWS or len(existing[1]) != last + 1 or cell(existing, 1, last) != COLLECTED_TITLE:
        return False
    return all(surname(cell(existing, 0, first + i * width)) == surname(expected[0][first + i * width])
               for i in range(managers))


# Запрос Sheets API: фон блока менеджера в строке (серый — выходной по графику, иначе белый).
# Диапазон задаём номерами, а не A1-адресом: gspread.batch_format спотыкается о кириллическое имя листа
def fill_requests(sheet_id: int, row: int, managers: list[ManagerDay]) -> list[dict]:
    requests = []
    for index, manager in enumerate(managers):
        start = len(COMMON_TITLES) + index * len(MANAGER_TITLES)
        grid = {"sheetId": sheet_id, "startRowIndex": row - 1, "endRowIndex": row,
                "startColumnIndex": start, "endColumnIndex": start + len(MANAGER_TITLES)}
        color = GREY if manager.worked is False else WHITE
        requests.append({"repeatCell": {"range": grid, "cell": {"userEnteredFormat": {"backgroundColor": color}},
                                        "fields": "userEnteredFormat.backgroundColor"}})
    return requests


# ---------- Google Sheets ----------

# Лист «Звонки»; нет — создаётся
def get_or_create_sheet(spreadsheet, columns: int):
    for sheet in spreadsheet.worksheets():
        if sheet.title == SHEET_NAME:
            return sheet
    return spreadsheet.add_worksheet(title=SHEET_NAME, rows=NEW_SHEET_ROWS, cols=columns)


# Записать дни в таблицу одним batch_update (строка даты перезаписывается). Возвращает причину ошибки или None.
# Значения пишем как есть (RAW): иначе «2/0» превратится в дату. Заливка не легла — только предупреждение
def write_days(days: list[DayCallStats], collected: datetime, opener: Callable | None = None) -> str | None:
    try:
        managers = days[0].managers
        header = header_rows(managers)
        last_column = column_letter(len(header[1]))
        spreadsheet = (opener or open_spreadsheet)()
        sheet = get_or_create_sheet(spreadsheet, len(header[1]))
        column_a, existing = sheet.batch_get(["A:A", f"1:{HEADER_ROWS}"])
        updates = []
        if not any(existing):
            updates.append({"range": f"A1:{last_column}{HEADER_ROWS}", "values": header})
        elif not header_matches(existing, header, len(managers)):
            raise ValueError(f"шапка листа «{SHEET_NAME}» не совпадает с составом менеджеров — переименуйте лист, "
                             "новый создастся сам")
        column_a = list(column_a)
        column_a += [[""]] * (HEADER_ROWS - len(column_a))
        rows = []
        for stats in days:
            row = find_row(column_a, stats.day)
            if row > len(column_a):
                column_a.append([f"{stats.day:%d.%m.%Y}"])
            rows.append(row)
            updates.append({"range": f"A{row}:{last_column}{row}", "values": [sheet_row(stats, collected)]})
        if max(rows) > sheet.row_count:
            sheet.add_rows(max(rows) - sheet.row_count + 100)
        sheet.batch_update(updates, value_input_option="RAW")
    except Exception as e:
        reason = error_text(e)
        logger.warning(f"Google Sheets (звонки): не записано: {reason}")
        return reason
    try:
        requests = [item for row, stats in zip(rows, days) for item in fill_requests(sheet.id, row, stats.managers)]
        if requests:
            spreadsheet.batch_update({"requests": requests})
    except Exception as e:
        logger.warning(f"Google Sheets (звонки): заливка выходных не задана: {error_text(e)}")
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
    # Один запрос за три дня (D−1 … D+1), но не позже текущего момента
    date_from = day_bounds(previous)[0]
    date_to = min(day_bounds(following)[1], now)
    raw_calls = (fetcher or fetch_calls)(api_time(date_from), api_time(date_to))
    try:
        calls = [parse_call(raw) for raw in raw_calls]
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
