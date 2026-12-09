from decimal import Decimal
from types import SimpleNamespace

import pytest
import requests
from pydantic import SecretStr

from services import avito_api
from services.avito_api import fetch_avito_balance, AvitoApiError

SECRET = "very-secret"


def fake_response(status: int, payload):
    def json():
        if isinstance(payload, Exception):
            raise payload
        return payload
    return SimpleNamespace(ok=status < 400, status_code=status, json=json)


@pytest.fixture
def avito(monkeypatch):
    calls = []
    answers = {}

    def fake_post(url, timeout, **kwargs):
        calls.append((url, kwargs))
        answer = answers[url.removeprefix(avito_api.AVITO_API_URL)]
        if isinstance(answer, Exception):
            raise answer
        return answer

    settings = SimpleNamespace(avito_client_id=SecretStr("client"), avito_client_secret=SecretStr(SECRET))
    monkeypatch.setattr(avito_api, "get_settings", lambda: settings)
    monkeypatch.setattr(avito_api.requests, "post", fake_post)
    return calls, answers, settings


# Токен, затем баланс в копейках → рубли с округлением
def test_fetch_avito_balance(avito):
    calls, answers, settings = avito
    answers["/token/"] = fake_response(200, {"access_token": "abc", "token_type": "Bearer"})
    answers["/cpa/v3/balanceInfo"] = fake_response(200, {"balance": 1234550})

    assert fetch_avito_balance() == Decimal("12346")
    assert calls[0][1]["data"] == {"grant_type": "client_credentials", "client_id": "client", "client_secret": SECRET}
    assert calls[1][1]["headers"]["Authorization"] == "Bearer abc"


# Ошибки: понятный текст без секретов
@pytest.mark.parametrize("token_answer, balance_answer, message", [
    (requests.ConnectionError(f"url with {SECRET}"), None, "Авито не ответил: ConnectionError"),
    (fake_response(401, {}), None, "Авито ответил HTTP 401 на /token/"),
    (fake_response(200, {}), None, "Авито не выдал токен"),
    (fake_response(200, {"access_token": "abc"}), fake_response(403, {}), "Авито ответил HTTP 403 на /cpa/v3/balanceInfo"),
    (fake_response(200, {"access_token": "abc"}), fake_response(200, ValueError()), "Авито вернул не JSON на /cpa/v3/balanceInfo"),
    (fake_response(200, {"access_token": "abc"}), fake_response(200, {}), "В ответе Авито нет баланса"),
])
def test_fetch_avito_balance_errors(avito, token_answer, balance_answer, message):
    calls, answers, settings = avito
    answers["/token/"] = token_answer
    answers["/cpa/v3/balanceInfo"] = balance_answer

    with pytest.raises(AvitoApiError) as error:
        fetch_avito_balance()

    assert str(error.value) == message
    assert SECRET not in str(error.value)


# Ключей нет в .env
def test_fetch_avito_balance_no_keys(avito):
    calls, answers, settings = avito
    settings.avito_client_secret = None

    with pytest.raises(AvitoApiError, match="AVITOAUTORIZATIONID"):
        fetch_avito_balance()
    assert calls == []
