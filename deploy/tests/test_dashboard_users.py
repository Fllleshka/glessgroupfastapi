from datetime import datetime

import pytest

from database import dashboard_db
from deploy import dashboard_users
from services import auth

PASSWORD = "верный-пароль-123"


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard_db, "dashboarddata", tmp_path / "dashboard.db")


# Подменяет getpass: выдаёт пароли по очереди
def enter(monkeypatch, *passwords):
    answers = iter(passwords)
    monkeypatch.setattr(dashboard_users, "getpass", lambda prompt: next(answers))


def add(monkeypatch, login="director"):
    enter(monkeypatch, PASSWORD, PASSWORD)
    return dashboard_users.main(["add", login])


def test_add(monkeypatch, capsys):
    assert add(monkeypatch, "Director") == 0

    assert auth.authenticate("director", PASSWORD, datetime.now()).user is not None
    output = capsys.readouterr().out
    assert "director добавлен" in output
    assert PASSWORD not in output
    assert add(monkeypatch) == 1
    assert "уже есть" in capsys.readouterr().out


@pytest.mark.parametrize("passwords, message", [
    ((PASSWORD, PASSWORD + "x"), "не совпадают"),
    (("123456789", "123456789"), "Пароль должен быть от 10"),
])
def test_add_rejected(monkeypatch, capsys, passwords, message):
    enter(monkeypatch, *passwords)

    assert dashboard_users.main(["add", "director"]) == 1
    assert message in capsys.readouterr().out
    assert auth.list_users() == []


def test_list(monkeypatch, capsys):
    assert dashboard_users.main(["list"]) == 0
    assert "Пользователей нет" in capsys.readouterr().out

    add(monkeypatch)
    user = auth.authenticate("director", PASSWORD, datetime.now()).user
    auth.create_session(user.id, datetime.now())
    capsys.readouterr()

    assert dashboard_users.main(["list"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("director | создан: ")
    assert "заблокирован до: нет | сессий: 1" in output


def test_remove(monkeypatch):
    add(monkeypatch)

    assert dashboard_users.main(["remove", "Director"]) == 0
    assert auth.list_users() == []
    assert dashboard_users.main(["remove", "director"]) == 1


def test_logout(monkeypatch, capsys):
    add(monkeypatch)
    user = auth.authenticate("director", PASSWORD, datetime.now()).user
    token = auth.create_session(user.id, datetime.now())

    assert dashboard_users.main(["logout", "director"]) == 0
    assert "Завершено сессий: 1" in capsys.readouterr().out
    assert auth.session_user(token, datetime.now()) is None
    assert dashboard_users.main(["logout", "никто"]) == 1


def test_bad_arguments():
    assert dashboard_users.main(["add"]) == 1
