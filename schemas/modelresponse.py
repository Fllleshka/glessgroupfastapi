from pydantic import BaseModel
from datetime import date, datetime
from typing import Literal

class CallCenterResponse(BaseModel):
    result: bool
    status: str
    comment: str

class ManagerStatusResult(BaseModel):
    name: str
    shortnumber: int
    status: str
    ok: bool

class ActivationResponse(BaseModel):
    date: date
    results: list[ManagerStatusResult]
    not_in_schedule: list[str]

class ScheduleResponse(BaseModel):
    year: int
    month: int
    schedule: dict[str, list[str]]

class SyncProductsResponse(BaseModel):
    created: int
    updated: int
    unchanged: int
    lost: int

class DromPricelistsResponse(BaseModel):
    in_stock: int
    on_request: int

class PricelistsResponse(BaseModel):
    offers: int

class AvitoPricelistsResponse(BaseModel):
    offers: int
    to_fix: int

class BalanceResponse(BaseModel):
    platform: str
    amount: int
    daily_spend: int | None
    days_left: int | None
    status: str

class ProcessPhotosResponse(BaseModel):
    processed: int
    photos: int
    skipped: int
    errors: int
    sheets_written: bool = True

class PhotoSlotResponse(BaseModel):
    slot: int
    only_main: int
    only_site: int
    different: int
    wrong_case: int

class ComparePhotosResponse(BaseModel):
    synced: bool
    differences: int
    folders: list[PhotoSlotResponse]

class EpcPhotosResponse(BaseModel):
    created: int
    removed: int
    kept: int
    not_found: int
    pending: int
    waiting: int
    total: int
    errors: list[str]

class WeeklyPhotosResponse(BaseModel):
    week_start: date
    week_end: date
    total: int
    people: dict[str, int]
    sheets_written: bool

class FileCheckResponse(BaseModel):
    file: str
    modified: datetime | None
    fresh: bool
    error: str | None

class CheckPricelistsResponse(BaseModel):
    checked: int
    stale: int
    files: list[FileCheckResponse]


# Последний запуск задачи по расписанию
class TaskRunItem(BaseModel):
    task_name: str
    schedule_time: str
    started_at: datetime
    finished_at: datetime | None
    status: Literal["ok", "error"]
    details: str | None
    error_message: str | None
    # Ежедневная задача не запускалась больше 26 часов
    overdue: bool

# Результат одной ночной проверки
class NightCheckItem(BaseModel):
    check_name: str
    status: str
    age_hours: float | None
    checked_at: datetime

# Баланс рекламного кабинета с прогнозом
class BalanceItem(BaseModel):
    platform: Literal["avito", "drom", "yandex_direct"]
    title: str
    amount: int
    checked_at: datetime
    daily_spend: int | None
    days_left: int | None
    day_change: int | None
    status: Literal["ok", "low", "unknown"]

# Фото сотрудника за прошлую неделю
class PrevWeekPerson(BaseModel):
    person: str
    photos: int

# Итоги прошлой недели (суббота–пятница)
class PrevWeekBlock(BaseModel):
    label: str
    total: int
    people: list[PrevWeekPerson]

# Фото сотрудника за текущую неделю
class CurrentWeekPerson(BaseModel):
    person: str
    week_photos: int
    week_numbers: int
    today_photos: int
    last_upload: datetime

# Текущая неделя: с субботы 00:00 до сейчас
class CurrentWeekBlock(BaseModel):
    since: datetime
    total_photos: int
    total_numbers: int
    today_photos: int
    people: list[CurrentWeekPerson]

# Раздел фото
class PhotosBlock(BaseModel):
    prev_week: PrevWeekBlock
    current_week: CurrentWeekBlock

# Один коммит развёрнутого репозитория
class CommitItem(BaseModel):
    repo: Literal["glessgroupfastapi", "glessgroup-local"]
    sha: str
    committed_at: datetime
    subject: str
    body: str | None

# Лента коммитов: сколько за 7 и 30 дней и последние сто, от новых к старым
class CommitsBlock(BaseModel):
    week: int
    month: int
    items: list[CommitItem]

# Всё для дашборда; раздел, который не удалось собрать, равен None
class DashboardResponse(BaseModel):
    generated_at: datetime
    tasks: list[TaskRunItem] | None
    night_checks: list[NightCheckItem] | None
    balances: list[BalanceItem] | None
    photos: PhotosBlock | None
    commits: CommitsBlock | None
    errors: list[str]


# Пропущенный без перезвона: время по Омску и последние 4 цифры номера
class MissedCallItem(BaseModel):
    time: str
    last_digits: str

# Звонки одного менеджера за день
class ManagerCallStats(BaseModel):
    name: str
    shortnumber: int
    accepted_6080: int
    direct_received: int
    direct_missed: int
    outgoing_placed: int
    outgoing_total: int
    talk_seconds: int
    # Работал по графику; None — неизвестно
    worked: bool | None

# Статистика звонков call-центра за день
class CallStatsResponse(BaseModel):
    day: date
    work_total: int
    work_received: int
    work_missed: int
    # None — звонков в рабочее время не было
    work_percent: int | None
    off_total: int
    off_received: int
    off_missed: int
    # Уникальные номера с пропуском вне рабочего времени и сколько из них перезвонили
    off_missed_numbers: int
    off_called_back: int
    no_callback: list[MissedCallItem]
    managers: list[ManagerCallStats]
    sheets_error: str | None = None

