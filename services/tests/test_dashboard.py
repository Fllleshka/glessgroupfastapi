from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from database.engine import BalancesBase
from database.models import BalanceHistory, PhotoUpload, PhotoWeek
from services import dashboard
from services.photo_stats import UNKNOWN

# Среда 23.12.2026; текущая неделя началась в субботу 19.12
NOW = datetime(2026, 12, 23, 12, 0)
PREV_START, CUR_START = datetime(2026, 12, 12), datetime(2026, 12, 19)


def task_row(started_at: str, finished_at: str | None = None) -> dict:
    return {"id": 1, "task_name": "Прайс Дром", "schedule_time": "01:00", "started_at": started_at,
            "finished_at": finished_at, "status": "ok", "details": "Позиций: 5", "error_message": None}


@pytest.mark.parametrize("age, overdue", [
    (timedelta(hours=25, minutes=59), False),
    (timedelta(hours=26), False),
    (timedelta(hours=26, minutes=1), True),
])
def test_task_overdue_boundary(age, overdue):
    rows = [task_row((NOW - age).isoformat())]

    assert dashboard.task_items(rows, NOW)[0]["overdue"] is overdue


def test_task_item_fields():
    rows = [task_row("2026-12-23T01:00:00", "2026-12-23T01:02:00")]

    assert dashboard.task_items(rows, NOW) == [{
        "task_name": "Прайс Дром", "schedule_time": "01:00",
        "started_at": datetime(2026, 12, 23, 1, 0), "finished_at": datetime(2026, 12, 23, 1, 2),
        "status": "ok", "details": "Позиций: 5", "error_message": None, "overdue": False}]


def test_balance_items_three_points():
    rows = {"avito": [(datetime(2026, 12, 21, 11), Decimal("5000")),
                      (datetime(2026, 12, 22, 11), Decimal("4000")),
                      (datetime(2026, 12, 23, 11), Decimal("2900.40"))]}

    assert dashboard.balance_items(rows) == [{
        "platform": "avito", "title": "Авито", "amount": 2900, "checked_at": datetime(2026, 12, 23, 11),
        "daily_spend": 1050, "days_left": 2, "day_change": -1100, "status": "low"}]


@pytest.mark.parametrize("rows, expected", [
    ({}, []),
    ({"drom": []}, []),
    ({"yandex_direct": [(datetime(2026, 12, 23, 11), Decimal("700"))],
      "drom": [(datetime(2026, 12, 23, 11), Decimal("100"))]},
     [("drom", "Дром", None, "unknown"), ("yandex_direct", "Яндекс Директ", None, "unknown")]),
])
def test_balance_items_platforms(rows, expected):
    items = dashboard.balance_items(rows)

    assert [(i["platform"], i["title"], i["day_change"], i["status"]) for i in items] == expected


def test_current_week_block():
    uploads = [
        (None, 50, datetime(2026, 12, 23, 9, 0)),
        ("Киреев В.В.", 5, datetime(2026, 12, 19, 0, 0)),     # ровно начало недели
        ("Киреев В.В.", 3, datetime(2026, 12, 22, 23, 59, 59)),
        ("Киреев В.В.", 2, datetime(2026, 12, 23, 0, 0)),     # ровно полночь — уже сегодня
        ("Секачев А.А.", 4, datetime(2026, 12, 20, 10, 0)),
        ("Секачев А.А.", 9, datetime(2026, 12, 18, 23, 59)),  # прошлая неделя
    ]

    assert dashboard.current_week_block(uploads, CUR_START, NOW) == {
        "since": CUR_START, "total_photos": 64, "total_numbers": 5, "today_photos": 52,
        "people": [
            {"person": "Киреев В.В.", "week_photos": 10, "week_numbers": 3, "today_photos": 2,
             "last_upload": datetime(2026, 12, 23, 0, 0)},
            {"person": "Секачев А.А.", "week_photos": 4, "week_numbers": 1, "today_photos": 0,
             "last_upload": datetime(2026, 12, 20, 10, 0)},
            {"person": UNKNOWN, "week_photos": 50, "week_numbers": 1, "today_photos": 50,
             "last_upload": datetime(2026, 12, 23, 9, 0)},
        ]}


@pytest.mark.parametrize("rows, expected", [
    ([(UNKNOWN, 90), ("Б", 3), ("А", 10)],
     [{"person": "А", "photos": 10}, {"person": "Б", "photos": 3}, {"person": UNKNOWN, "photos": 90}]),
    ([("А", 1), (UNKNOWN, 0)], [{"person": "А", "photos": 1}]),
    ([], []),
])
def test_prev_week_people(rows, expected):
    assert dashboard.prev_week_people(rows) == expected


# Базы в памяти: настоящие файлы не трогаем
@pytest.fixture
def balances_session():
    engine = create_engine("sqlite://")
    BalancesBase.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def upload(processed_at: datetime, photos: int, user_name: str | None) -> PhotoUpload:
    return PhotoUpload(run_id=1, processed_at=processed_at, number="1001", photos=photos, user_name=user_name)


def test_prev_week_from_photo_weeks(products_session):
    products_session.add_all([
        PhotoWeek(week_start=PREV_START.date(), person=UNKNOWN, photos=2),
        PhotoWeek(week_start=PREV_START.date(), person="Киреев В.В.", photos=40),
        PhotoWeek(week_start=datetime(2026, 12, 5).date(), person="Старый", photos=99),
        upload(datetime(2026, 12, 15), 5, "Не из сводки"),
    ])
    products_session.commit()

    assert dashboard.load_photos(products_session, NOW)["prev_week"] == {
        "label": "12.12–18.12.2026", "total": 42,
        "people": [{"person": "Киреев В.В.", "photos": 40}, {"person": UNKNOWN, "photos": 2}]}


def test_prev_week_fallback_to_uploads(products_session):
    products_session.add_all([
        upload(datetime(2026, 12, 11, 23, 59), 5, "До недели"),
        upload(PREV_START, 5, "Киреев В.В."),
        upload(datetime(2026, 12, 18, 23, 59), 3, None),
        upload(CUR_START, 4, "Киреев В.В."),
    ])
    products_session.commit()

    photos = dashboard.load_photos(products_session, NOW)

    assert photos["prev_week"] == {
        "label": "12.12–18.12.2026", "total": 8,
        "people": [{"person": "Киреев В.В.", "photos": 5}, {"person": UNKNOWN, "photos": 3}]}
    assert photos["current_week"]["total_photos"] == 4


def test_load_balances_reads_only(balances_session):
    balances_session.add_all([
        BalanceHistory(platform="avito", checked_at=datetime(2026, 12, 23, 11), amount=Decimal("2000")),
        BalanceHistory(platform="avito", checked_at=datetime(2026, 12, 22, 11), amount=Decimal("3000")),
    ])
    balances_session.commit()

    items = dashboard.load_balances(balances_session)

    assert [(i["amount"], i["day_change"], i["daily_spend"], i["days_left"]) for i in items] == [(2000, -1000, 1000, 2)]
    assert balances_session.query(BalanceHistory).count() == 2


def commit_row(sha: str, committed_at: str) -> dict:
    return {"repo": "glessgroup-local", "sha": sha, "committed_at": committed_at, "subject": "Правка",
            "body": None}


def test_commits_block():
    rows = [commit_row("0804de31b89f1c224f733cd28d452f0c4e62d56b", "2026-12-23T10:00:00")]

    assert dashboard.commits_block(rows, 1, 4) == {"week": 1, "month": 4, "items": [{
        "repo": "glessgroup-local", "sha": "0804de3", "committed_at": datetime(2026, 12, 23, 10, 0),
        "subject": "Правка", "body": None}]}


# Неделя и месяц — ровно 7 и 30 суток назад, граница включается; чтение из базы подменено
def test_load_commits_periods(monkeypatch):
    rows = [commit_row(str(i) * 40, (NOW - age).isoformat()) for i, age in enumerate([
        timedelta(0), timedelta(days=7), timedelta(days=7, seconds=1),
        timedelta(days=30), timedelta(days=30, seconds=1)])]
    monkeypatch.setattr(dashboard, "count_commits_since",
                        lambda since: sum(row["committed_at"] >= since for row in rows))
    monkeypatch.setattr(dashboard, "get_commits", lambda limit: rows[:limit])

    block = dashboard.load_commits(NOW.replace(microsecond=500000))

    assert (block["week"], block["month"], len(block["items"])) == (2, 4, 5)
