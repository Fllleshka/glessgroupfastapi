import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from database import dashboard_db
from services import auth

NOW = datetime(2026, 12, 24, 12, 0)
PASSWORD = "верный-пароль-123"


# База во временной папке с одним пользователем
@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "dashboard.db"
    monkeypatch.setattr(dashboard_db, "dashboarddata", path)
    dashboard_db.init_dashboard_db()
    auth.create_user("Director", PASSWORD, NOW)
    return path


# Несколько неудачных попыток подряд
def fail(times, now=NOW):
    return [auth.authenticate("director", "не тот пароль", now) for _ in range(times)]


def test_hash_and_verify():
    stored = auth.hash_password(PASSWORD)

    assert auth.verify_password(PASSWORD, stored)
    assert not auth.verify_password(PASSWORD + "x", stored)
    # Соль каждый раз новая
    assert stored != auth.hash_password(PASSWORD)


def test_hash_format():
    algorithm, n, r, p, salt, digest = auth.hash_password(PASSWORD).split("$")

    assert (algorithm, n, r, p) == ("scrypt", "16384", "8", "1")
    assert len(auth.base64.b64decode(salt)) == 16
    assert len(auth.base64.b64decode(digest)) == 64


@pytest.mark.parametrize("stored", ["", "abc", "md5$1$1$1$YQ==$YQ==", "scrypt$x$8$1$YQ==$YQ==",
                                    "scrypt$16384$8$1$!!$!!"])
def test_verify_broken_hash(stored):
    assert not auth.verify_password(PASSWORD, stored)


def test_unknown_login_checks_dummy_hash(db, monkeypatch):
    checked = []
    real = auth.verify_password
    monkeypatch.setattr(auth, "verify_password",
                        lambda password, stored: checked.append(stored) or real(password, stored))

    assert auth.authenticate("никто", PASSWORD, NOW) == (None, False)
    assert checked == [auth.DUMMY_HASH]


def test_create_user(db):
    assert [u["login"] for u in auth.list_users(NOW)] == ["director"]
    assert auth.authenticate(" DIRECTOR ", PASSWORD, NOW).user.login == "director"
    with pytest.raises(sqlite3.IntegrityError):
        auth.create_user("director", PASSWORD)
    with pytest.raises(ValueError):
        auth.create_user("short", "")
    auth.create_user("short", "7")
    assert auth.authenticate("short", "7", NOW).user.login == "short"
    with pytest.raises(ValueError):
        auth.create_user("  ", PASSWORD)


def test_lock_after_five_failures(db):
    results = fail(5)

    assert [r.just_locked for r in results] == [False] * 4 + [True]
    assert all(r.user is None for r in results)
    # Заблокированной учётке не помогает и верный пароль; повторного флага нет
    assert auth.authenticate("director", PASSWORD, NOW + timedelta(minutes=14, seconds=59)) == (None, False)
    assert fail(1, NOW + timedelta(minutes=1)) == [(None, False)]


def test_unlock_after_15_minutes(db):
    fail(5)
    later = NOW + timedelta(minutes=15)

    # После блокировки попытки считаются заново
    assert fail(1, later) == [(None, False)]
    assert auth.authenticate("director", PASSWORD, later).user.login == "director"


def test_success_resets_counter(db):
    fail(4)
    assert auth.authenticate("director", PASSWORD, NOW).user is not None
    assert dashboard_db.get_user("director")["failed_attempts"] == 0
    assert not any(r.just_locked for r in fail(4))


def test_session_stored_hashed(db):
    user = auth.authenticate("director", PASSWORD, NOW).user

    token = auth.create_session(user.id, NOW)

    assert auth.session_user(token, NOW) == user
    assert auth.session_user("чужой", NOW) is None
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT * FROM dashboard_sessions").fetchall()
    assert len(rows) == 1
    assert token not in rows[0]
    assert rows[0][1] == auth.hashlib.sha256(token.encode()).hexdigest()


def test_session_expires_at_180_days(db):
    user = auth.authenticate("director", PASSWORD, NOW).user
    token = auth.create_session(user.id, NOW)
    border = NOW + timedelta(days=180)

    assert auth.session_user(token, border - timedelta(seconds=1)) == user
    assert auth.session_user(token, border) is None
    # Строка удалена: даже с прежним временем сессии больше нет
    assert auth.session_user(token, NOW) is None


def test_delete_sessions_and_user(db):
    user = auth.authenticate("director", PASSWORD, NOW).user
    first, second, third = (auth.create_session(user.id, NOW) for _ in range(3))

    auth.delete_session(first)
    assert auth.session_user(first, NOW) is None
    assert auth.list_users(NOW)[0]["sessions"] == 2
    assert auth.delete_user_sessions("Director") == 2
    assert auth.delete_user_sessions("никто") is None

    token = auth.create_session(user.id, NOW)
    assert auth.delete_user("director")
    assert not auth.delete_user("director")
    assert auth.session_user(token, NOW) is None
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM dashboard_sessions").fetchone() == (0,)


# Сбой базы не проглатывается: доступ не выдаётся
def test_db_error_is_raised(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard_db, "dashboarddata", tmp_path / "нет" / "dashboard.db")

    with pytest.raises(sqlite3.Error):
        auth.authenticate("director", PASSWORD, NOW)
    with pytest.raises(sqlite3.Error):
        auth.session_user("token", NOW)
