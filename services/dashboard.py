# Данные для дашборда директора (сайт local.gless.group).
# Сверху — чистая математика на готовых данных (тестируется без базы), снизу — тонкие функции чтения из баз.
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.dashboard_db import (count_commits_since, get_commits, get_latest_night_checks,
                                   get_latest_task_runs)
from database.models import BalanceHistory, PhotoUpload, PhotoWeek
from services.balances import balance_forecast
from services.photo_stats import UNKNOWN, week_bounds, week_label, week_summary

# Ежедневная задача просрочена, если последний запуск начался раньше, чем столько времени назад
TASK_OVERDUE_AFTER = timedelta(hours=26)
# Площадки с балансом и их названия на странице (в этом порядке и выводятся)
BALANCE_PLATFORMS = {"avito": "Авито", "drom": "Дром", "yandex_direct": "Яндекс Директ"}


# ---------- Чистые функции ----------

# Функция подготовки задач: rows — последние запуски из task_runs, добавляется признак overdue
def task_items(rows: Iterable[Mapping], now: datetime) -> list[dict]:
    items = []
    for row in rows:
        started_at = datetime.fromisoformat(row["started_at"])
        finished_at = row["finished_at"]
        items.append({
            "task_name": row["task_name"],
            "schedule_time": row["schedule_time"],
            "started_at": started_at,
            "finished_at": datetime.fromisoformat(finished_at) if finished_at else None,
            "status": row["status"],
            "details": row["details"],
            "error_message": row["error_message"],
            "overdue": now - started_at > TASK_OVERDUE_AFTER,
        })
    return items


# Функция подготовки балансов: площадка → проверки (время, баланс) по возрастанию времени.
# Последняя проверка — текущий баланс, все предыдущие — история. Площадки без проверок пропускаются
def balance_items(rows_by_platform: Mapping[str, list[tuple[datetime, Decimal]]]) -> list[dict]:
    items = []
    for platform, title in BALANCE_PLATFORMS.items():
        rows = rows_by_platform.get(platform)
        if not rows:
            continue
        *history, (checked_at, amount) = rows
        forecast = balance_forecast(history, amount, checked_at)
        items.append({
            "platform": platform,
            "title": title,
            "amount": round(forecast.amount),
            "checked_at": checked_at,
            "daily_spend": None if forecast.daily_spend is None else round(forecast.daily_spend),
            "days_left": forecast.days_left,
            "day_change": None if forecast.day_change is None else round(forecast.day_change),
            "status": forecast.status,
        })
    return items


# Функция ключа сортировки: больше фото — выше, «Неопределено» всегда в конце
def _people_order(person: str, photos: int) -> tuple[bool, int, str]:
    return person == UNKNOWN, -photos, person


# Функция подготовки прошлой недели: rows — пары (сотрудник, фото).
# Нулевое «Неопределено» (так его всегда пишет save_week) не показываем
def prev_week_people(rows: Iterable[tuple[str, int]]) -> list[dict]:
    people = [(person, photos) for person, photos in rows if person != UNKNOWN or photos > 0]
    people.sort(key=lambda item: _people_order(*item))
    return [{"person": person, "photos": photos} for person, photos in people]


# Функция сборки блока прошлой недели
def prev_week_block(rows: Iterable[tuple[str, int]], start: datetime, end: datetime) -> dict:
    people = prev_week_people(rows)
    return {"label": week_label(start, end), "total": sum(item["photos"] for item in people), "people": people}


# Функция разбивки загрузок текущей недели по сотрудникам.
# uploads — тройки (сотрудник или None, фото, когда разобрано); одна загрузка — одна папка-номер
def current_week_people(uploads: Iterable[tuple[str | None, int, datetime]], week_start: datetime,
                        now: datetime) -> list[dict]:
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    people: dict[str, dict] = {}
    for user_name, photos, processed_at in uploads:
        if processed_at < week_start:
            continue
        person = user_name or UNKNOWN
        item = people.setdefault(person, {"person": person, "week_photos": 0, "week_numbers": 0,
                                          "today_photos": 0, "last_upload": processed_at})
        item["week_photos"] += photos
        item["week_numbers"] += 1
        if processed_at >= today:
            item["today_photos"] += photos
        item["last_upload"] = max(item["last_upload"], processed_at)
    return sorted(people.values(), key=lambda item: _people_order(item["person"], item["week_photos"]))


# Функция сборки блока текущей недели: итоги считаются по людям
def current_week_block(uploads: Iterable[tuple[str | None, int, datetime]], week_start: datetime,
                       now: datetime) -> dict:
    people = current_week_people(uploads, week_start, now)
    return {
        "since": week_start,
        "total_photos": sum(item["week_photos"] for item in people),
        "total_numbers": sum(item["week_numbers"] for item in people),
        "today_photos": sum(item["today_photos"] for item in people),
        "people": people,
    }


# Функция сборки блока коммитов: rows — строки из таблицы commits (от новых к старым), sha сокращается до 7 знаков
def commits_block(rows: Iterable[Mapping], week: int, month: int) -> dict:
    items = [{
        "repo": row["repo"],
        "sha": row["sha"][:7],
        "committed_at": datetime.fromisoformat(row["committed_at"]),
        "subject": row["subject"],
        "body": row["body"],
    } for row in rows]
    return {"week": week, "month": month, "items": items}


# ---------- Чтение из баз (только чтение, ничего не сохраняется) ----------

# Функция получения задач из базы дашборда
def load_tasks(now: datetime) -> list[dict]:
    return task_items(get_latest_task_runs(), now)


# Функция получения последнего пакета ночных проверок
def load_night_checks() -> list[dict]:
    return get_latest_night_checks()


# Функция получения блока коммитов: счётчики за 7 и 30 дней и лента из последних ста
def load_commits(now: datetime) -> dict:
    week, month = (count_commits_since((now - timedelta(days=days)).isoformat(timespec="seconds"))
                   for days in (7, 30))
    return commits_block(get_commits(100), week, month)


# Функция получения балансов из balance_history
def load_balances(session: Session) -> list[dict]:
    query = (select(BalanceHistory.platform, BalanceHistory.checked_at, BalanceHistory.amount)
             .where(BalanceHistory.platform.in_(BALANCE_PLATFORMS))
             .order_by(BalanceHistory.checked_at))
    rows_by_platform: dict[str, list[tuple[datetime, Decimal]]] = {}
    for row in session.execute(query):
        rows_by_platform.setdefault(row.platform, []).append((row.checked_at, Decimal(row.amount)))
    return balance_items(rows_by_platform)


# Функция получения фото прошлой недели: из photo_weeks, а пока сводки нет — подсчётом по загрузкам
def load_prev_week(session: Session, start: datetime, end: datetime) -> dict:
    query = select(PhotoWeek.person, PhotoWeek.photos).where(PhotoWeek.week_start == start.date())
    rows = [(row.person, row.photos) for row in session.execute(query)]
    if not rows:
        summary = week_summary(session, start, end)
        rows = summary.people + [(UNKNOWN, summary.unknown_photos)]
    return prev_week_block(rows, start, end)


# Функция получения блока фото: прошлая и текущая недели (суббота–пятница)
def load_photos(session: Session, now: datetime) -> dict:
    prev_start, cur_start = week_bounds(now)
    query = (select(PhotoUpload.user_name, PhotoUpload.photos, PhotoUpload.processed_at)
             .where(PhotoUpload.processed_at >= cur_start))
    uploads = [(row.user_name, row.photos, row.processed_at) for row in session.execute(query)]
    return {
        "prev_week": load_prev_week(session, prev_start, cur_start),
        "current_week": current_week_block(uploads, cur_start, now),
    }
