import pytest
from fastapi.testclient import TestClient

from database import dashboard_db
from main import mainapp


@pytest.fixture(scope="session")
def app():
    return mainapp()


@pytest.fixture(scope="session")
def client(app):
    with TestClient(app) as c:   # with ← запускает lifespan
        yield c


# Запуски задач в базу дашборда не пишем, а собираем; сигнатура как у log_run
@pytest.fixture(autouse=True)
def task_runs(monkeypatch):
    runs = []

    def fake_log_run(task_name, schedule_time, started, status, details=None, error_message=None):
        runs.append({"task_name": task_name, "schedule_time": schedule_time, "started": started,
                     "status": status, "details": details, "error_message": error_message})

    monkeypatch.setattr(dashboard_db, "log_run", fake_log_run)
    return runs


# Паузы и повторы запросов к Билайну в тестах не ждём
@pytest.fixture(autouse=True)
def no_beeline_sleep(monkeypatch):
    monkeypatch.setattr("services.beeline.sleep", lambda seconds: None)
