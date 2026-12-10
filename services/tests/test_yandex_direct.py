from decimal import Decimal
from types import SimpleNamespace

import pytest
import requests
from pydantic import SecretStr

from services import yandex_direct
from services.yandex_direct import fetch_yandex_direct_balance, YandexDirectError, DIRECT_API_URL

TOKEN = "y0_secret"


def fake_response(status: int, payload):
    def json():
        if isinstance(payload, Exception):
            raise payload
        return payload
    return SimpleNamespace(ok=status < 400, status_code=status, json=json)


@pytest.fixture
def direct(monkeypatch):
    state = {"answer": None, "calls": []}
    settings = SimpleNamespace(yandex_direct_token=SecretStr(TOKEN))

    def fake_post(url, json, timeout):
        state["calls"].append((url, json))
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return state["answer"]

    monkeypatch.setattr(yandex_direct, "get_settings", lambda: settings)
    monkeypatch.setattr(yandex_direct.requests, "post", fake_post)
    return state, settings


# Баланс общего счёта; запрос — AccountManagement.Get с токеном в теле
def test_fetch_yandex_direct_balance(direct):
    state, settings = direct
    state["answer"] = fake_response(200, {"data": {"Accounts": [{"AccountID": 1, "Amount": "15234.56", "Currency": "RUB"}],
                                                   "ActionsResult": []}})

    assert fetch_yandex_direct_balance() == Decimal("15235")
    url, body = state["calls"][0]
    assert url == DIRECT_API_URL
    assert body == {"method": "AccountManagement", "token": TOKEN, "locale": "ru",
                    "param": {"Action": "Get", "SelectionCriteria": {}}}


@pytest.mark.parametrize("answer, message", [
    (requests.ConnectionError(TOKEN), "Яндекс Директ не ответил: ConnectionError"),
    (fake_response(500, {}), "Яндекс Директ ответил HTTP 500"),
    (fake_response(200, ValueError()), "Яндекс Директ вернул не JSON"),
    (fake_response(200, {"error_code": 53, "error_str": "Ошибка авторизации", "error_detail": ""}),
     "Яндекс Директ: Ошибка авторизации, код 53"),
    (fake_response(200, {"error_code": 58, "error_str": "Незавершенная регистрация", "error_detail": "Заявка не одобрена"}),
     "Яндекс Директ: Незавершенная регистрация (Заявка не одобрена), код 58"),
    (fake_response(200, {"data": {"Accounts": []}}), "В ответе Яндекс Директа нет общего счёта"),
    (fake_response(200, {"data": {"Accounts": [{"AccountID": 1}]}}), "Не смог разобрать баланс в ответе Яндекс Директа"),
])
def test_fetch_yandex_direct_balance_errors(direct, answer, message):
    state, settings = direct
    state["answer"] = answer

    with pytest.raises(YandexDirectError) as error:
        fetch_yandex_direct_balance()
    assert str(error.value) == message
    assert TOKEN not in str(error.value)


def test_fetch_yandex_direct_balance_no_token(direct):
    state, settings = direct
    settings.yandex_direct_token = None

    with pytest.raises(YandexDirectError, match="YANDEXDIRECTTOKEN"):
        fetch_yandex_direct_balance()
    assert state["calls"] == []
