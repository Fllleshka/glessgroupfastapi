from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from database.engine import get_balances_session, get_products_session
from main import mainapp
from routers import dashboard
from routers.auth import require_session

TASKS = [{"task_name": "Прайс Дром", "schedule_time": "01:00", "started_at": "2026-12-23T01:00:00",
          "finished_at": "2026-12-23T01:02:00", "status": "ok", "details": "Позиций: 5",
          "error_message": None, "overdue": False}]
CHECKS = [{"check_name": "Выгрузка 1С", "status": "ok", "age_hours": 2.5, "checked_at": "2026-12-23T02:00:00"}]
BALANCES = [{"platform": "avito", "title": "Авито", "amount": 2900, "checked_at": "2026-12-23T11:00:00",
             "daily_spend": 1050, "days_left": 2, "day_change": -1100, "status": "low"}]
PHOTOS = {
    "prev_week": {"label": "12.12–18.12.2026", "total": 40,
                  "people": [{"person": "Киреев В.В.", "photos": 40}]},
    "current_week": {"since": "2026-12-19T00:00:00", "total_photos": 10, "total_numbers": 3, "today_photos": 2,
                     "people": [{"person": "Киреев В.В.", "week_photos": 10, "week_numbers": 3,
                                 "today_photos": 2, "last_upload": "2026-12-23T09:15:00"}]},
}
COMMITS = {"week": 1, "month": 2, "items": [
    {"repo": "glessgroupfastapi", "sha": "ce85cff", "committed_at": "2026-12-23T18:40:00",
     "subject": "Дашборд: лента коммитов", "body": "Данные пишутся при деплое."},
    {"repo": "glessgroup-local", "sha": "0804de3", "committed_at": "2026-12-10T09:05:00",
     "subject": "Версия 1.4", "body": None},
]}


# Своё приложение без lifespan (TestClient без with): базы не создаются и не открываются.
# Сессии и все функции чтения подменены
@pytest.fixture
def api(monkeypatch):
    app = mainapp()
    app.dependency_overrides[get_balances_session] = lambda: None
    app.dependency_overrides[get_products_session] = lambda: None
    # Вход проверяется отдельно, в test_auth.py
    app.dependency_overrides[require_session] = lambda: None
    monkeypatch.setattr(dashboard, "load_tasks", lambda now: TASKS)
    monkeypatch.setattr(dashboard, "load_night_checks", lambda: CHECKS)
    monkeypatch.setattr(dashboard, "load_balances", lambda session: BALANCES)
    monkeypatch.setattr(dashboard, "load_photos", lambda session, now: PHOTOS)
    monkeypatch.setattr(dashboard, "load_commits", lambda now: COMMITS)
    return TestClient(app)


def test_dashboard(api):
    response = api.get("/api/v1/dashboard")

    assert response.status_code == 200
    body = response.json()
    assert datetime.fromisoformat(body.pop("generated_at")) <= datetime.now()
    assert body == {"tasks": TASKS, "night_checks": CHECKS, "balances": BALANCES, "photos": PHOTOS,
                    "commits": COMMITS, "errors": []}


def broken(*args):
    raise RuntimeError("нет базы")


@pytest.mark.parametrize("section, loader", [
    ("tasks", "load_tasks"),
    ("night_checks", "load_night_checks"),
    ("balances", "load_balances"),
    ("photos", "load_photos"),
    ("commits", "load_commits"),
])
def test_dashboard_broken_section(api, monkeypatch, section, loader):
    monkeypatch.setattr(dashboard, loader, broken)

    response = api.get("/api/v1/dashboard")

    assert response.status_code == 200
    body = response.json()
    assert body[section] is None
    assert body["errors"] == [f"{section}: RuntimeError: нет базы"]
    others = {"tasks", "night_checks", "balances", "photos", "commits"} - {section}
    assert all(body[name] is not None for name in others)


# Данные не проходят модель — тоже ошибка только своего раздела, не 500
def test_dashboard_invalid_data(api, monkeypatch):
    monkeypatch.setattr(dashboard, "load_night_checks", lambda: [{"check_name": "Без полей"}])

    response = api.get("/api/v1/dashboard")

    assert response.status_code == 200
    assert response.json()["night_checks"] is None
    assert response.json()["errors"][0].startswith("night_checks: ValidationError")


@pytest.mark.parametrize("origin, allowed", [
    ("https://local.gless.group", "https://local.gless.group"),
    ("https://evil.example", None),
])
def test_dashboard_cors(api, origin, allowed):
    response = api.get("/api/v1/dashboard", headers={"Origin": origin})

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == allowed
