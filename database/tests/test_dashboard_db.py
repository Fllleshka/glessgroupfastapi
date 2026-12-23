import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from database import dashboard_db


# База дашборда во временной папке: у каждого теста своя чистая база
@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard_db, "dashboarddata", tmp_path / "dashboard.db")
    dashboard_db.init_dashboard_db()
    return dashboard_db


# Запись запуска задачи с типовыми значениями
def add_run(dashboard, task_name, schedule_time="01:00", started_at="2026-12-21T01:00:00", status="ok",
            details=None):
    dashboard.log_task_run(task_name=task_name, schedule_time=schedule_time, started_at=started_at,
                           finished_at=None, status=status, details=details)


# Создание таблиц и повторный вызов
def test_init_creates_tables_twice(tmp_path, monkeypatch):
    path = tmp_path / "dashboard.db"
    monkeypatch.setattr(dashboard_db, "dashboarddata", path)

    dashboard_db.init_dashboard_db()
    dashboard_db.init_dashboard_db()

    with closing(sqlite3.connect(path)) as conn:
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"task_runs", "pricelist_status", "night_checks"} <= names


# Последний запуск каждой задачи, по возрастанию schedule_time
def test_get_latest_task_runs(dashboard):
    add_run(dashboard, "Дром", schedule_time="01:00", started_at="2026-12-20T01:00:00", status="error")
    add_run(dashboard, "Дром", schedule_time="01:00", started_at="2026-12-21T01:00:00", status="ok")
    add_run(dashboard, "Синхронизация", schedule_time="00:00", started_at="2026-12-21T00:00:00")

    runs = dashboard.get_latest_task_runs()

    assert [(r["task_name"], r["schedule_time"], r["started_at"], r["status"]) for r in runs] == [
        ("Синхронизация", "00:00", "2026-12-21T00:00:00", "ok"),
        ("Дром", "01:00", "2026-12-21T01:00:00", "ok"),
    ]


# Последняя запись по каждой площадке
def test_get_latest_pricelists(dashboard):
    dashboard.log_pricelist("drom", 100, "2026-12-20T01:00:00", "ok")
    dashboard.log_pricelist("drom", 120, "2026-12-21T01:00:00", "ok", "details")
    dashboard.log_pricelist("vk", 50, "2026-12-21T01:10:00", "error")

    rows = dashboard.get_latest_pricelists()

    assert [(r["platform"], r["positions"], r["status"], r["details"]) for r in rows] == [
        ("drom", 120, "ok", "details"),
        ("vk", 50, "error", None),
    ]


# Последний пакет ночных проверок с общей отметкой времени
def test_get_latest_night_checks(dashboard):
    dashboard.log_night_check("vkontakte.xml", "ok", 3.5, checked_at="2026-12-20 02:00:00")
    dashboard.log_night_check("vkontakte.xml", "ok", 4.0, checked_at="2026-12-21 02:00:00")
    dashboard.log_night_check("drom.xml", "stale", 30.0, checked_at="2026-12-21 02:00:00")

    rows = dashboard.get_latest_night_checks()

    assert [(r["check_name"], r["status"], r["age_hours"], r["checked_at"]) for r in rows] == [
        ("vkontakte.xml", "ok", 4.0, "2026-12-21 02:00:00"),
        ("drom.xml", "stale", 30.0, "2026-12-21 02:00:00"),
    ]


# Без checked_at подставляется значение по умолчанию
def test_log_night_check_default_checked_at(dashboard):
    dashboard.log_night_check("vkontakte.xml", "ok", None)

    rows = dashboard.get_latest_night_checks()

    assert len(rows) == 1
    assert rows[0]["checked_at"]


# История задачи: старые запуски и чужие задачи не попадают
@pytest.mark.parametrize("days, expected", [
    (7, ["fresh"]),
    (30, ["fresh", "old"]),
])
def test_get_task_history(dashboard, days, expected):
    now = datetime.now()
    add_run(dashboard, "Дром", started_at=(now - timedelta(days=1)).isoformat(), details="fresh")
    add_run(dashboard, "Дром", started_at=(now - timedelta(days=10)).isoformat(), details="old")
    add_run(dashboard, "Другая", started_at=now.isoformat(), details="other")

    history = dashboard.get_task_history("Дром", days=days)

    assert [r["details"] for r in history] == expected


# Недопустимый статус нарушает CHECK: ошибка не пробрасывается, запись не появляется, пишется WARNING
def test_log_task_run_bad_status(dashboard, caplog):
    with caplog.at_level(logging.WARNING):
        add_run(dashboard, "Дром", status="bad")

    assert dashboard.get_latest_task_runs() == []
    assert any(r.levelno == logging.WARNING for r in caplog.records)


# Сбой записи (папки базы нет) не пробрасывается ни одной из функций записи, пишется WARNING
@pytest.mark.parametrize("write", [
    lambda d: d.log_task_run("Дром", "01:00", "2026-12-21T01:00:00", None, "ok", None),
    lambda d: d.log_pricelist("drom", 100, "2026-12-21T01:00:00", "ok"),
    lambda d: d.log_night_check("vkontakte.xml", "ok", 3.5),
], ids=["log_task_run", "log_pricelist", "log_night_check"])
def test_write_failure_is_swallowed(tmp_path, monkeypatch, caplog, write):
    monkeypatch.setattr(dashboard_db, "dashboarddata", tmp_path / "нет" / "dashboard.db")

    with caplog.at_level(logging.WARNING):
        write(dashboard_db)

    assert any(r.levelno == logging.WARNING for r in caplog.records)


# log_run пишет одну строку с переданными значениями и проставляет finished_at
def test_log_run(dashboard):
    started = datetime.now().isoformat()

    dashboard.log_run("Дром", "01:00", started, "error", details="подробности", error_message="нет доступа")

    runs = dashboard.get_latest_task_runs()
    assert len(runs) == 1
    run = runs[0]
    assert (run["task_name"], run["schedule_time"], run["started_at"], run["status"],
            run["details"], run["error_message"]) == ("Дром", "01:00", started, "error",
                                                      "подробности", "нет доступа")
    assert datetime.fromisoformat(started) <= datetime.fromisoformat(run["finished_at"])
