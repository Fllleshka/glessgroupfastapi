import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from config import get_settings
from database.engine import databasedir
from database.models import PhotoRun, PhotoUpload, PhotoWeek

# Учёт загрузки фото: кто сколько загрузил. Сначала всё пишется в базу, потом в Google Sheets
# (таблица Logs, лист «Фотографии»). Не записалось в таблицу — допишется при следующем разборе.

SHEET_NAME = "Фотографии"
# Файл ключа сервисного аккаунта Google (в .gitignore), ключ таблицы — GOOGLESHEETKEY в .env
KEY_FILE = databasedir / "keyforgooglesheets.json"
UNKNOWN = "Неопределено"
# Блок 4 «Обработанные фотографии»: шапка в строке 29, данные с 30-й строки
RUNS_HEADER_ROW, RUNS_FIRST_ROW = 29, 30
# Блок 5 «Недельная сводка»: шапка в строке 1, данные со 2-й строки
WEEKS_FIRST_ROW = 2

logger = logging.getLogger(__name__)


class SheetsError(Exception):
    """Google Sheets не настроен или недоступен"""


# ---------- Сотрудники ----------

# Сотрудник, найденный по SID владельца файла
@dataclass(frozen=True)
class Person:
    key: str
    shortname: str


# SID к одному виду: без приставки PySID: (так его хранил старый код), в верхнем регистре
def normalize_sid(value: str | None) -> str | None:
    if not value:
        return None
    value = value.strip()
    if value.upper().startswith("PYSID:"):
        value = value[len("PYSID:"):]
    return value.upper() or None


# Сотрудники с заполненным SID: SID → сотрудник. users — строки таблицы users (поля key, shortname, sid)
def people_by_sid(users: Iterable) -> dict[str, Person]:
    result = {}
    for user in users:
        sid = normalize_sid(user.sid)
        if sid:
            result[sid] = Person(user.key, user.shortname)
    return result


# Фамилия — первое слово: «Киреев В.В.», «Киреев Валентин» → «киреев». По ней ищем колонки в таблице
def surname(text: str | None) -> str:
    parts = (text or "").split()
    return parts[0].lower() if parts else ""


# ---------- База ----------

# Запуск разбора и его позиции в базу. uploads — services.photos.Upload
def save_run(session: Session, uploads: list, people: dict[str, Person], now: datetime) -> PhotoRun:
    run = PhotoRun(processed_at=now, folders=len(uploads), photos=sum(u.photos for u in uploads),
                   sheets_written=False)
    session.add(run)
    session.flush()
    for upload in uploads:
        person = people.get(normalize_sid(upload.sid))
        session.add(PhotoUpload(run_id=run.id, processed_at=now, number=upload.number, photos=upload.photos,
                                owner_sid=upload.sid, owner_account=upload.account,
                                user_key=person.key if person else None,
                                user_name=person.shortname if person else None))
    session.commit()
    return run


def run_uploads(session: Session, run: PhotoRun) -> list[PhotoUpload]:
    return list(session.scalars(select(PhotoUpload).where(PhotoUpload.run_id == run.id)
                                .order_by(PhotoUpload.id)))


# Запуски, которые ещё не попали в таблицу, по порядку
def pending_runs(session: Session) -> list[tuple[PhotoRun, list[PhotoUpload]]]:
    runs = session.scalars(select(PhotoRun).where(PhotoRun.sheets_written.is_(False)).order_by(PhotoRun.id))
    return [(run, run_uploads(session, run)) for run in runs]


# Фото по сотрудникам: короткое ФИО (None — «Неопределено») → сколько фото, в порядке появления
def photos_by_person(uploads: Iterable) -> dict[str | None, int]:
    result: dict[str | None, int] = {}
    for upload in uploads:
        result[upload.user_name] = result.get(upload.user_name, 0) + upload.photos
    return result


# Для карточки разбора: номер → фамилия (или «Неопределено»); итог по людям, больше фото — выше,
# «Неопределено» в конце
def run_card_data(uploads: list) -> tuple[dict[str, str], list[tuple[str, int]]]:
    owners = {u.number: (u.user_name.split()[0] if u.user_name else UNKNOWN) for u in uploads}
    totals = photos_by_person(uploads)
    people = sorted(((name, count) for name, count in totals.items() if name), key=lambda item: -item[1])
    if None in totals:
        people.append((UNKNOWN, totals[None]))
    return owners, people


# ---------- Google Sheets: разбор ----------

# Номер колонки → буква: 1 → A, 7 → G, 27 → AA
def column_letter(index: int) -> str:
    letters = ""
    while index:
        index, rest = divmod(index - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return letters


def column_index(letter: str) -> int:
    index = 0
    for char in letter:
        index = index * 26 + ord(char) - ord("A") + 1
    return index


# Число из ячейки таблицы: «1 234», «12,0», пусто → 0
def to_int(value) -> int:
    text = str(value or "").replace("\xa0", "").replace(" ", "").replace(",", ".")
    try:
        return int(float(text))
    except ValueError:
        return 0


def cell(rows: list, row: int, col: int = 0):
    return rows[row][col] if row < len(rows) and col < len(rows[row]) else ""


def time_text(moment: datetime, seconds: bool = True) -> str:
    return moment.strftime("%d.%m.%Y %H:%M:%S" if seconds else "%d.%m.%Y %H:%M")


# Что дописать в таблицу по запускам runs. values — прочитанные диапазоны:
# "A:A" (блок 1), "F:F" (блок 4), "G2:H7" (блок 2: ФИО и счётчик), "G29:K29" (шапка блока 4)
def build_runs_update(values: dict[str, list], runs: list[tuple]) -> list[dict]:
    updates = []
    # Блок 1: №, время, сколько папок, сколько фото
    next_row = len(values["A:A"]) + 1
    for offset, (run, _) in enumerate(runs):
        row = next_row + offset
        updates.append({"range": f"A{row}:D{row}",
                        "values": [[row - 1, time_text(run.processed_at), run.folders, run.photos]]})

    # Блок 4: дата-время и фото по сотрудникам из шапки (без «Неопределено» — там такой колонки нет)
    header = values["G29:K29"][0] if values["G29:K29"] else []
    next_row = max(RUNS_FIRST_ROW, len(values["F:F"]) + 1)
    last_column = column_letter(column_index("F") + len(header))
    for offset, (run, uploads) in enumerate(runs):
        totals: dict[str, int] = {}
        for name, count in photos_by_person(uploads).items():
            if name:
                totals[surname(name)] = totals.get(surname(name), 0) + count
        row = next_row + offset
        updates.append({"range": f"F{row}:{last_column}{row}",
                        "values": [[time_text(run.processed_at, seconds=False),
                                    *[totals.get(surname(title), 0) for title in header]]]})

    # Блок 2: прибавляем к счётчикам; кого нет в списке (и ненайденные) — в «Неопределено»
    block = values["G2:H7"]
    names = [surname(cell(block, i)) for i in range(6)]
    counters = [to_int(cell(block, i, 1)) for i in range(6)]
    unknown_row = names.index(surname(UNKNOWN)) if surname(UNKNOWN) in names else None
    for _, uploads in runs:
        for name, count in photos_by_person(uploads).items():
            key = surname(name) if name else surname(UNKNOWN)
            if key in names:
                counters[names.index(key)] += count
            elif unknown_row is not None:
                counters[unknown_row] += count
    updates.append({"range": "H2:H7", "values": [[value] for value in counters]})
    updates.append({"range": "I2", "values": [[time_text(runs[-1][0].processed_at, seconds=False)]]})
    return updates


RUNS_RANGES = ["A:A", "F:F", "G2:H7", "G29:K29"]


# Таблица GOOGLESHEETKEY. Нет ключа таблицы или файла ключа — SheetsError
def open_spreadsheet():
    key = get_settings().google_sheet_key
    if not key:
        raise SheetsError("в .env не задан GOOGLESHEETKEY")
    if not KEY_FILE.exists():
        raise SheetsError(f"нет файла ключа {KEY_FILE.name}")
    import gspread

    client = gspread.service_account(filename=str(KEY_FILE))
    return client.open_by_key(key)


# Лист «Фотографии»
def open_sheet():
    return open_spreadsheet().worksheet(SHEET_NAME)


def read_ranges(sheet, ranges: list[str]) -> dict[str, list]:
    return dict(zip(ranges, sheet.batch_get(ranges)))


# Причина ошибки для лога и карточки: без длинных ответов Google
def error_text(error: Exception) -> str:
    text = str(error).strip().splitlines()[0] if str(error).strip() else ""
    return f"{type(error).__name__}: {text[:150]}" if text else type(error).__name__


# Дописать в таблицу все незаписанные запуски. Возвращает причину ошибки или None, если всё записано.
# Таблицу открываем, только если есть что писать
def sync_sheets(session: Session, opener: Callable | None = None) -> str | None:
    runs = pending_runs(session)
    if not runs:
        return None
    try:
        sheet = (opener or open_sheet)()
        updates = build_runs_update(read_ranges(sheet, RUNS_RANGES), runs)
        sheet.batch_update(updates, value_input_option="USER_ENTERED")
    except Exception as e:
        reason = error_text(e)
        logger.warning(f"Google Sheets (фото): не записано запусков {len(runs)}: {reason}")
        return reason
    for run, _ in runs:
        run.sheets_written = True
    session.commit()
    return None


# ---------- Неделя ----------

# Последняя закончившаяся неделя: с субботы 00:00 по пятницу 24:00 (end — суббота 00:00, не включительно)
def week_bounds(now: datetime) -> tuple[datetime, datetime]:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = midnight - timedelta(days=(now.weekday() - 5) % 7)
    return end - timedelta(days=7), end


# «05.12–11.12.2026»
def week_label(start: datetime | date, end: datetime | date) -> str:
    last = end - timedelta(days=1)
    return f"{start:%d.%m}–{last:%d.%m.%Y}"


# Ненайденная учётка за неделю
@dataclass
class UnknownOwner:
    owner: str
    photos: int = 0
    numbers: list[str] = field(default_factory=list)


@dataclass
class WeekSummary:
    start: datetime
    end: datetime
    people: list[tuple[str, int]] = field(default_factory=list)      # больше фото — выше
    unknown_photos: int = 0
    unknown_owners: list[UnknownOwner] = field(default_factory=list)
    total: int = 0


def week_summary(session: Session, start: datetime, end: datetime) -> WeekSummary:
    uploads = session.scalars(select(PhotoUpload)
                              .where(PhotoUpload.processed_at >= start, PhotoUpload.processed_at < end)
                              .order_by(PhotoUpload.id))
    summary = WeekSummary(start, end)
    people: dict[str, int] = {}
    owners: dict[str, UnknownOwner] = {}
    for upload in uploads:
        summary.total += upload.photos
        if upload.user_name:
            people[upload.user_name] = people.get(upload.user_name, 0) + upload.photos
            continue
        summary.unknown_photos += upload.photos
        label = upload.owner_account or upload.owner_sid or "владелец не определён"
        owner = owners.setdefault(label, UnknownOwner(label))
        owner.photos += upload.photos
        owner.numbers.append(upload.number)
    summary.people = sorted(people.items(), key=lambda item: -item[1])
    summary.unknown_owners = sorted(owners.values(), key=lambda owner: -owner.photos)
    return summary


# Недельная сводка в базу: при повторном запуске за ту же неделю записи заменяются
def save_week(session: Session, summary: WeekSummary) -> None:
    start = summary.start.date()
    session.execute(delete(PhotoWeek).where(PhotoWeek.week_start == start))
    for person, photos in summary.people:
        session.add(PhotoWeek(week_start=start, person=person, photos=photos))
    session.add(PhotoWeek(week_start=start, person=UNKNOWN, photos=summary.unknown_photos))
    session.commit()


WEEK_RANGES = ["M:M", "N1:T1", "G2:H7"]
# Строка недели в блоке 5 — обычные границы со всех сторон у каждой ячейки (и между ячейками)
BORDER = {"style": "SOLID"}
BORDER_SIDES = ("top", "bottom", "left", "right", "innerVertical")


# Запрос Sheets API «границы вокруг каждой ячейки диапазона» для одной строки: "M2:T2" → updateBorders.
# Диапазон задаём номерами строк и колонок (с нуля, конец не включительно), а не A1-адресом:
# gspread.batch_format спотыкается о кириллическое имя листа («IncorrectCellLabel: 'Фотографии'!M2»).
# Имя листа перед адресом («'Фотографии'!M2:T2») отбрасываем
def borders_request(sheet_id: int, a1_range: str) -> dict:
    # «'Фотографии'!M2:T2» → «M2:T2»: имя листа не нужно, лист задаётся sheet_id
    first, last = a1_range.rsplit("!", 1)[-1].split(":")
    first_col, row = re.fullmatch(r"([A-Z]+)(\d+)", first).groups()
    last_col = re.fullmatch(r"([A-Z]+)\d+", last).group(1)
    grid = {"sheetId": sheet_id, "startRowIndex": int(row) - 1, "endRowIndex": int(row),
            "startColumnIndex": column_index(first_col) - 1, "endColumnIndex": column_index(last_col)}
    return {"updateBorders": {"range": grid, **{side: BORDER for side in BORDER_SIDES}}}


# Строка недели в блоке 5. values: "M:M" (подписи недель), "N1:T1" (шапка: сотрудники, «Неопределено»,
# «Общее число»). Неделя уже есть в таблице — перезаписываем её строку
def build_week_update(values: dict[str, list], summary: WeekSummary) -> list[dict]:
    label = week_label(summary.start, summary.end)
    labels = [cell(values["M:M"], i) for i in range(len(values["M:M"]))]
    row = labels.index(label) + 1 if label in labels else max(WEEKS_FIRST_ROW, len(labels) + 1)
    header = values["N1:T1"][0] if values["N1:T1"] else []
    known = {}
    for person, photos in summary.people:
        known[surname(person)] = known.get(surname(person), 0) + photos
    titles = [surname(title) for title in header]
    # Сотрудники, которых нет в шапке, считаются в «Неопределено», чтобы сходилось «Общее число»
    outside = sum(photos for name, photos in known.items() if name not in titles)
    row_values = []
    for title in titles:
        if title == surname(UNKNOWN):
            row_values.append(summary.unknown_photos + outside)
        elif title == "общее":
            row_values.append(summary.total)
        else:
            row_values.append(known.get(title, 0))
    last_column = column_letter(column_index("M") + len(header))
    return [{"range": f"M{row}:{last_column}{row}", "values": [[label, *row_values]]}]


# Блок 2 после недельной сводки: счётчики — фото текущей недели (с субботы 00:00 до запуска), а не
# накопленные с начала. Обнулять нельзя: разборы с 00:00 до запуска в 02:10 уже относятся к новой неделе.
# block — прочитанный "G2:H7"; кого нет в списке (и ненайденные) — в «Неопределено»
def build_counters_update(block: list, current: WeekSummary, moment: datetime) -> list[dict]:
    names = [surname(cell(block, i)) for i in range(6)]
    counters = [0] * 6
    unknown_row = names.index(surname(UNKNOWN)) if surname(UNKNOWN) in names else None
    for person, photos in current.people:
        if surname(person) in names:
            counters[names.index(surname(person))] += photos
        elif unknown_row is not None:
            counters[unknown_row] += photos
    if unknown_row is not None:
        counters[unknown_row] += current.unknown_photos
    return [{"range": "H2:H7", "values": [[value] for value in counters]},
            {"range": "I2", "values": [[time_text(moment, seconds=False)]]}]


# Записать неделю в таблицу: строка недели (с границами) и, если передана текущая неделя, счётчики блока 2.
# Возвращает причину ошибки или None. Границы не легли — только предупреждение в лог: данные уже записаны
def write_week(summary: WeekSummary, opener: Callable | None = None, *,
               current: WeekSummary | None = None, moment: datetime | None = None) -> str | None:
    try:
        sheet = (opener or open_sheet)()
        values = read_ranges(sheet, WEEK_RANGES)
        updates = build_week_update(values, summary)
        # Адрес строки берём до batch_update: gspread дописывает в словари имя листа («'Фотографии'!M2:T2»)
        week_range = updates[0]["range"]
        if current is not None:
            updates += build_counters_update(values["G2:H7"], current, moment or datetime.now())
        sheet.batch_update(updates, value_input_option="USER_ENTERED")
    except Exception as e:
        reason = error_text(e)
        logger.warning(f"Google Sheets (фото за неделю): не записано: {reason}")
        return reason
    try:
        sheet.spreadsheet.batch_update({"requests": [borders_request(sheet.id, week_range)]})
    except Exception as e:
        logger.warning(f"Google Sheets (фото за неделю): границы строки недели не заданы: {error_text(e)}")
    return None
