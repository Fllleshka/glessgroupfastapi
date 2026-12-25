import logging
from datetime import datetime

import pytest
from fastapi import HTTPException

from database import dashboard_db
from database.task_run import TaskRun


# Запуски в базу не пишем, а собираем; сигнатура как у log_run
@pytest.fixture
def runs(monkeypatch):
    records = []

    def fake_log_run(task_name, schedule_time, started, status, details=None, error_message=None):
        records.append({"task_name": task_name, "schedule_time": schedule_time, "started": started,
                        "status": status, "details": details, "error_message": error_message})

    monkeypatch.setattr(dashboard_db, "log_run", fake_log_run)
    return records


# Функция проверки единственной записи
def assert_run(runs, status, details=None, error_message=None):
    assert len(runs) == 1
    run = runs[0]
    assert (run["task_name"], run["schedule_time"]) == ("Задача", "01:00")
    assert (run["status"], run["details"], run["error_message"]) == (status, details, error_message)
    assert datetime.fromisoformat(run["started"]) <= datetime.now()


def test_ok(runs):
    with TaskRun("Задача", "01:00") as run:
        run.ok("Позиций: 5")

    assert_run(runs, "ok", details="Позиций: 5")


def test_error(runs):
    with TaskRun("Задача", "01:00") as run:
        run.error("нет доступа", details="подробности")

    assert_run(runs, "error", details="подробности", error_message="нет доступа")


# Статус «error» с подробностями без текста ошибки (ночная проверка)
def test_record_error_without_message(runs):
    with TaskRun("Задача", "01:00") as run:
        run.record("error", details="Не обновилось: 1")

    assert_run(runs, "error", details="Не обновилось: 1")


def test_second_record_is_ignored(runs, caplog):
    with caplog.at_level(logging.WARNING):
        with TaskRun("Задача", "01:00") as run:
            run.error("первая")
            run.ok("вторая")

    assert_run(runs, "error", error_message="первая")
    assert "повторная запись" in caplog.text


def test_unexpected_exception_is_recorded_and_raised(runs):
    with pytest.raises(RuntimeError, match="boom"):
        with TaskRun("Задача", "01:00"):
            raise RuntimeError("boom")

    assert_run(runs, "error", error_message="RuntimeError: boom")


def test_http_exception_detail(runs):
    with pytest.raises(HTTPException):
        with TaskRun("Задача", "01:00"):
            raise HTTPException(status_code=503, detail="График недоступен")

    assert_run(runs, "error", error_message="График недоступен")


# Исключение после записи не добавляет вторую строку и не подменяет первую
def test_exception_after_record_keeps_first(runs):
    with pytest.raises(RuntimeError):
        with TaskRun("Задача", "01:00") as run:
            run.ok()
            raise RuntimeError("boom")

    assert_run(runs, "ok")


def test_nothing_recorded_without_exception(runs, caplog):
    with caplog.at_level(logging.WARNING):
        with TaskRun("Задача", "01:00"):
            pass

    assert runs == []
    assert "без записи результата" in caplog.text


# Длинный многострочный текст (как у ошибок SQLAlchemy): первая строка, не длиннее 300 символов, с «…»
def test_unexpected_exception_message_is_shortened(runs):
    message = "database is locked " + "x" * 400 + "\n[SQL: INSERT INTO products VALUES (?)]\n[parameters: ('secret',)]"

    with pytest.raises(RuntimeError):
        with TaskRun("Задача", "01:00"):
            raise RuntimeError(message)

    assert_run(runs, "error", error_message="RuntimeError: database is locked " + "x" * 266 + "…")


# Короткая первая строка многострочного текста: остальное отброшено, «…» показывает обрезку
def test_http_exception_detail_is_shortened(runs):
    with pytest.raises(HTTPException):
        with TaskRun("Задача", "01:00"):
            raise HTTPException(status_code=500, detail="Сбой базы\n[SQL: SELECT 1]")

    assert_run(runs, "error", error_message="Сбой базы…")


# Явный вызов error() текст не меняет
def test_explicit_error_is_not_shortened(runs):
    with TaskRun("Задача", "01:00") as run:
        run.error("первая\n" + "y" * 400)

    assert_run(runs, "error", error_message="первая\n" + "y" * 400)
