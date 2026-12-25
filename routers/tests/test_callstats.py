from datetime import date, datetime, timedelta

import pytest
import requests
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from database.engine import ProductsBase, UsersBase, get_products_session, get_users_session
from database.models import Users
from routers import callcenter
from services import call_stats
from services.call_stats import OMSK


# Уведомления в Telegram не отправляем, а собираем в список
@pytest.fixture(autouse=True)
def telegram_messages(monkeypatch):
    messages = []
    monkeypatch.setattr(callcenter, "notify_call_stats", lambda build: messages.append(build()))
    monkeypatch.setattr(callcenter, "notify_call_stats_error", messages.append)
    return messages


# Базы в памяти с одним менеджером
@pytest.fixture
def test_db(app):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    UsersBase.metadata.create_all(engine)
    ProductsBase.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Users(key="MANAGER", firstname="Иван", secondname="Иванов", patronymic="Иванович",
                          shortname="Иванов И.И.", fullname="Иванов Иван Иванович", shortnumber=207,
                          callcenter=True))
        session.commit()

    def override():
        with Session(engine) as session:
            yield session

    app.dependency_overrides[get_users_session] = override
    app.dependency_overrides[get_products_session] = override
    yield
    app.dependency_overrides.pop(get_users_session, None)
    app.dependency_overrides.pop(get_products_session, None)
    engine.dispose()


# API Билайна, график и таблицу подменяем там, где они используются
@pytest.fixture
def periods(monkeypatch):
    calls = []

    def fake_fetch(date_from, date_to):
        calls.append((date_from, date_to))
        return []

    def broken_sheets():
        raise RuntimeError("нет связи")

    monkeypatch.setattr(call_stats, "fetch_calls", fake_fetch)
    monkeypatch.setattr(call_stats, "load_month_schedule", lambda year, month: {"ИВАНОВ И.И.": ["9"] * 31})
    monkeypatch.setattr(call_stats, "open_spreadsheet", broken_sheets)
    return calls


def test_sheets_error_still_200(client, test_db, periods, telegram_messages, task_runs):
    response = client.post("/api/v1/callstats?day=2026-12-23")

    assert response.status_code == 200
    body = response.json()
    assert body["day"] == "2026-12-23"
    assert body["sheets_error"] == "RuntimeError: нет связи"
    assert body["managers"][0]["name"] == "Иванов И.И."
    assert body["managers"][0]["worked"] is True
    assert "Google Sheets не обновлён" in telegram_messages[0]
    assert [(run["task_name"], run["schedule_time"], run["status"]) for run in task_runs] == [
        ("Статистика звонков", "00:15", "error")]


def test_success(client, test_db, periods, monkeypatch, telegram_messages, task_runs):
    monkeypatch.setattr(call_stats, "write_days", lambda days, collected, opener=None: None)

    response = client.post("/api/v1/callstats?day=2026-12-23")

    assert response.status_code == 200
    assert response.json()["sheets_error"] is None
    assert response.json()["work_percent"] is None
    assert periods == [("2026-12-21T18:00:00.000Z", "2026-12-22T18:00:00.000Z"),
                       ("2026-12-22T18:00:00.000Z", "2026-12-23T18:00:00.000Z"),
                       ("2026-12-23T18:00:00.000Z", "2026-12-24T18:00:00.000Z")]
    assert task_runs[0]["status"] == "ok"
    assert telegram_messages[0].startswith("📞 Звонки 6080 за 23.12.2026 (ср)")


def test_default_day_is_yesterday(client, test_db, periods, monkeypatch):
    monkeypatch.setattr(call_stats, "write_days", lambda days, collected, opener=None: None)

    response = client.post("/api/v1/callstats")

    yesterday = datetime.now(OMSK).date() - timedelta(days=1)
    assert response.json()["day"] == yesterday.isoformat()


def test_future_day(client, test_db, periods):
    day = date.today() + timedelta(days=3)

    assert client.post(f"/api/v1/callstats?day={day}").status_code == 422
    assert periods == []


@pytest.mark.parametrize("error", [requests.ConnectionError, requests.Timeout, requests.HTTPError,
                                   call_stats.BeelineApiError])
def test_beeline_error(client, test_db, periods, monkeypatch, telegram_messages, task_runs, error):
    def broken(date_from, date_to):
        raise error("внутренняя подробность")

    monkeypatch.setattr(call_stats, "fetch_calls", broken)

    response = client.post("/api/v1/callstats?day=2026-12-23")

    assert response.status_code == 502
    assert "внутренняя подробность" not in response.text
    assert telegram_messages[0].startswith("API Билайн:")
    assert task_runs[0]["status"] == "error"


# Дозаполнение прошлых дней: notify=false — без карточки, запуск в журнале остаётся
def test_no_notify(client, test_db, periods, monkeypatch, telegram_messages, task_runs):
    monkeypatch.setattr(call_stats, "write_days", lambda days, collected, opener=None: None)

    response = client.post("/api/v1/callstats?day=2026-12-23&notify=false")

    assert response.status_code == 200
    assert telegram_messages == []
    assert task_runs[0]["status"] == "ok"


def test_no_notify_error(client, test_db, periods, monkeypatch, telegram_messages, task_runs):
    def broken(date_from, date_to):
        raise requests.Timeout("долго")

    monkeypatch.setattr(call_stats, "fetch_calls", broken)

    response = client.post("/api/v1/callstats?day=2026-12-23&notify=false")

    assert response.status_code == 502
    assert telegram_messages == []
    assert task_runs[0]["status"] == "error"
