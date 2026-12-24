import pytest
from fastapi.testclient import TestClient

from database import dashboard_db
from database.engine import get_balances_session, get_products_session
from main import mainapp
from routers import auth, dashboard
from services.auth import create_user

PASSWORD = "верный-пароль-123"
ORIGIN = "https://local.gless.group"


# Своё приложение без lifespan, база дашборда — временная; https, чтобы клиент возвращал Secure cookie
@pytest.fixture
def locked():
    return []


@pytest.fixture
def api(tmp_path, monkeypatch, locked):
    monkeypatch.setattr(dashboard_db, "dashboarddata", tmp_path / "dashboard.db")
    dashboard_db.init_dashboard_db()
    create_user("director", PASSWORD)
    monkeypatch.setattr(auth, "notify_login_locked", locked.append)
    app = mainapp()
    app.dependency_overrides[get_balances_session] = lambda: None
    app.dependency_overrides[get_products_session] = lambda: None
    monkeypatch.setattr(dashboard, "load_tasks", lambda now: [])
    monkeypatch.setattr(dashboard, "load_night_checks", lambda: [])
    monkeypatch.setattr(dashboard, "load_balances", lambda session: [])
    monkeypatch.setattr(dashboard, "load_photos", lambda session, now: None)
    return TestClient(app, base_url="https://testserver")


def sign_in(api, login="director", password=PASSWORD):
    return api.post("/api/v1/auth/login", json={"login": login, "password": password})


def test_login_sets_cookie(api):
    response = sign_in(api, login="Director")

    assert response.status_code == 200
    assert response.json() == {"login": "director"}
    name_value, *attributes = response.headers["set-cookie"].split("; ")
    assert name_value.startswith("gg_session=")
    assert len(name_value) > len("gg_session=") + 40
    assert {a.lower() for a in attributes} == {"httponly", "secure", "samesite=lax", "path=/api/v1",
                                               "max-age=15552000"}


def test_login_failures_look_the_same(api, locked):
    wrong = sign_in(api, password="не тот пароль")
    unknown = sign_in(api, login="никто")
    for _ in range(4):
        sign_in(api, password="не тот пароль")
    blocked = sign_in(api)
    sign_in(api, password="не тот пароль")

    for response in (wrong, unknown, blocked):
        assert response.status_code == 401
        assert response.json() == {"detail": "Неверный логин или пароль"}
        assert "set-cookie" not in response.headers
    assert locked == ["director"]


def test_me_and_logout(api):
    assert api.get("/api/v1/auth/me").status_code == 401
    sign_in(api)
    token = api.cookies["gg_session"]
    assert api.get("/api/v1/auth/me").json() == {"login": "director"}

    response = api.post("/api/v1/auth/logout")

    assert response.status_code == 204
    attributes = {a.lower() for a in response.headers["set-cookie"].split("; ")[1:]}
    assert attributes == {"httponly", "secure", "samesite=lax", "path=/api/v1", "max-age=0"}
    assert "gg_session" not in api.cookies
    # Старый токен больше не действует, даже если его прислать
    api.cookies.set("gg_session", token)
    assert api.get("/api/v1/auth/me").status_code == 401


def test_logout_without_session(api):
    assert api.post("/api/v1/auth/logout").status_code == 204


def test_dashboard_requires_login(api):
    response = api.get("/api/v1/dashboard", headers={"Origin": ORIGIN})
    assert response.status_code == 401
    assert response.json() == {"detail": "Нужен вход"}
    # Без этого заголовка страница не смогла бы прочитать 401 и показать форму входа
    assert response.headers["access-control-allow-origin"] == ORIGIN

    api.cookies.set("gg_session", "поддельный".encode().hex())
    assert api.get("/api/v1/dashboard").status_code == 401

    api.cookies.clear()
    sign_in(api)
    assert api.get("/api/v1/dashboard").status_code == 200


@pytest.mark.parametrize("origin, allowed", [(ORIGIN, True), ("https://evil.example", False)])
def test_login_preflight(api, origin, allowed):
    response = api.options("/api/v1/auth/login", headers={
        "Origin": origin, "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type"})

    assert response.status_code == (200 if allowed else 400)
    assert response.headers.get("access-control-allow-origin") == (origin if allowed else None)
    if allowed:
        assert response.headers["access-control-allow-credentials"] == "true"
