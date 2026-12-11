import logging

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from database import insertintables
from database.insertintables import readusersfromenv, UserSeed, syncusers, initusers, SyncResult
from database.models import Users


# Данные сотрудника как после readusersfromenv (в .env FIRSTNAME — фамилия, SECONDNAME — имя)
def seed_data(**overrides) -> dict:
    data = {"key": "IVANOV", "firstname": "Вадим", "secondname": "Иванов", "patronymic": "Игоревич",
            "shortnumber": "105", "telegramid": "111", "callcenter": "true"}
    return {**data, **overrides}


# Разбор переменных окружения: группировка по ключу и перекрёст FIRSTNAME/SECONDNAME
def test_readusersfromenv():
    environ = {
        "USER_IVANOV_FIRSTNAME": "Иванов",
        "USER_IVANOV_SECONDNAME": "Вадим",
        "USER_IVANOV_PATRONYMIC": "Игоревич",
        "USER_IVANOV_SHORTNUMBER": "105",
        "USER_ANNA_MARIA_TELEGRAMID": "222",   # ключ с подчёркиванием
        "USER_IVANOV_UNKNOWN": "x",            # неизвестное поле — пропускается
        "USER_NOFIELD": "x",                   # нет поля — пропускается
        "OTHER_VAR": "x",                      # не сотрудник
    }

    assert readusersfromenv(environ) == [
        {"key": "ANNA_MARIA", "telegramid": "222"},
        {"key": "IVANOV", "secondname": "Иванов", "firstname": "Вадим", "patronymic": "Игоревич",
         "shortnumber": "105"},
    ]


def test_readusersfromenv_empty():
    assert readusersfromenv({"PATH": "/bin"}) == []


# Проверка данных: пробелы, пустые строки, приведение типов, вычисляемые поля
def test_user_seed():
    seed = UserSeed(**seed_data(firstname="  Вадим ", sid="", dateforsheets=" "))

    assert seed.firstname == "Вадим"
    assert seed.shortnumber == 105
    assert seed.telegramid == 111
    assert seed.callcenter is True
    assert seed.sid is None
    assert seed.dateforsheets is None
    assert seed.shortname == "Иванов В.И."
    assert seed.fullname == "Иванов Вадим Игоревич"


@pytest.mark.parametrize("overrides, field, expected", [
    ({"shortnumber": ""}, "shortnumber", None),
    ({"telegramid": "  "}, "telegramid", None),
    ({"callcenter": ""}, "callcenter", False),
    ({"callcenter": "false"}, "callcenter", False),
])
def test_user_seed_empty_values(overrides, field, expected):
    assert getattr(UserSeed(**seed_data(**overrides)), field) == expected


@pytest.mark.parametrize("overrides", [
    {"firstname": ""},                 # пустое имя
    {"shortnumber": "abc"},            # номер не число
    {"key": "K" * 51},                 # ключ длиннее 50
    {"secondname": "Ф" * 101},         # фамилия длиннее 100
    {"extra": "x"},                    # лишнее поле
])
def test_user_seed_errors(overrides):
    with pytest.raises(ValidationError):
        UserSeed(**seed_data(**overrides))


def test_user_seed_missing_field():
    data = seed_data()
    del data["patronymic"]

    with pytest.raises(ValidationError):
        UserSeed(**data)


# Синхронизация: добавление, без изменений, обновление
def test_syncusers(db_session):
    first = [UserSeed(**seed_data()), UserSeed(**seed_data(key="PETROV", secondname="Петров", shortnumber="106"))]

    assert syncusers(db_session, first) == SyncResult(created=2, updated=0, unchanged=0)
    assert syncusers(db_session, first) == SyncResult(created=0, updated=0, unchanged=2)

    changed = [UserSeed(**seed_data(telegramid="999")), UserSeed(**seed_data(key="PETROV", secondname="Петров", shortnumber="106"))]
    assert syncusers(db_session, changed) == SyncResult(created=0, updated=1, unchanged=1)

    ivanov = db_session.scalar(select(Users).where(Users.key == "IVANOV"))
    assert ivanov.telegramid == 999
    assert ivanov.shortname == "Иванов В.И."
    assert len(db_session.scalars(select(Users)).all()) == 2


# Сотрудника, которого убрали из .env, синхронизация не удаляет
def test_syncusers_keeps_missing(db_session):
    syncusers(db_session, [UserSeed(**seed_data()), UserSeed(**seed_data(key="PETROV", secondname="Петров"))])

    assert syncusers(db_session, [UserSeed(**seed_data())]) == SyncResult(created=0, updated=0, unchanged=1)
    assert len(db_session.scalars(select(Users)).all()) == 2


# Загрузка при старте: сотрудник с ошибкой пропускается, остальные записываются
def test_initusers(monkeypatch, users_sessionmaker, db_session, caplog):
    monkeypatch.setattr(insertintables, "load_dotenv", lambda path: None)
    monkeypatch.setattr(insertintables, "UsersSession", users_sessionmaker)
    monkeypatch.setattr(insertintables, "readusersfromenv",
                        lambda: [seed_data(), seed_data(key="BROKEN", shortnumber="abc")])

    with caplog.at_level(logging.ERROR):
        result = initusers()

    assert result == SyncResult(created=1, updated=0, unchanged=0)
    assert "BROKEN" in caplog.text
    assert [user.key for user in db_session.scalars(select(Users))] == ["IVANOV"]


# Сотрудников в .env нет — база не трогается
def test_initusers_no_users(monkeypatch, users_sessionmaker, caplog):
    monkeypatch.setattr(insertintables, "load_dotenv", lambda path: None)
    monkeypatch.setattr(insertintables, "UsersSession", users_sessionmaker)
    monkeypatch.setattr(insertintables, "readusersfromenv", lambda: [])

    with caplog.at_level(logging.WARNING):
        assert initusers() is None
    assert "нет сотрудников" in caplog.text
