from decimal import Decimal
from types import SimpleNamespace

import pytest
import requests

from services import drom_balance
from services.drom_balance import parse_drom_balance, fetch_drom_balance, read_drom_cookie, DromBalanceError, DROM_SESSION_EXPIRED

# Как на настоящей странице кабинета (знак рубля — отдельным тегом с числовой ссылкой)
PAGE = ('<div class="personal-box personal-balance-info"><div class="payCol">'
        '<div class="personal-balance-info__balance" title=""> 4 421.90<i class=\'currency currency__rub\'>&#8381;</i> </div>'
        '<div class="predictionDaysHolder"></div></div></div>')


@pytest.mark.parametrize("html, expected", [
    (PAGE, Decimal("4422")),
    ('<div class="personal-balance-info__balance">12 000₽</div>', Decimal("12000")),
    ('<div class="personal-balance-info__balance">0,40 ₽</div>', Decimal("0")),
    ('<div class="personal-balance-info__balance">1&#160;234,60</div>', Decimal("1235")),
])
def test_parse_drom_balance(html, expected):
    assert parse_drom_balance(html) == expected


@pytest.mark.parametrize("html", ['<div>Вход</div>', '<div class="personal-balance-info__balance">—</div>'])
def test_parse_drom_balance_errors(html):
    with pytest.raises(DromBalanceError):
        parse_drom_balance(html)


# Подменяем запрос к Дрому
@pytest.fixture
def drom(monkeypatch, tmp_path):
    cookie_file = tmp_path / "drom_cookie.txt"
    cookie_file.write_text("ring=abc; login=1\n", encoding="utf-8")
    state = {"answer": SimpleNamespace(is_redirect=False, status_code=200, ok=True, text=PAGE), "calls": []}

    def fake_get(url, timeout, allow_redirects, headers):
        state["calls"].append(headers)
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return state["answer"]

    monkeypatch.setattr(drom_balance.requests, "get", fake_get)
    return cookie_file, state


def test_fetch_drom_balance(drom):
    cookie_file, state = drom

    assert fetch_drom_balance(cookie_file) == Decimal("4422")
    assert state["calls"][0]["Cookie"] == "ring=abc; login=1"


@pytest.mark.parametrize("answer, message", [
    (SimpleNamespace(is_redirect=True, status_code=302, ok=False, text=""), DROM_SESSION_EXPIRED),
    (SimpleNamespace(is_redirect=False, status_code=200, ok=True, text="<html>Вход</html>"), DROM_SESSION_EXPIRED),
    (SimpleNamespace(is_redirect=False, status_code=503, ok=False, text=""), "Дром ответил HTTP 503"),
    (requests.ConnectionError("x"), "Дром не ответил: ConnectionError"),
])
def test_fetch_drom_balance_errors(drom, answer, message):
    cookie_file, state = drom
    state["answer"] = answer

    with pytest.raises(DromBalanceError) as error:
        fetch_drom_balance(cookie_file)
    assert str(error.value) == message


def test_fetch_drom_balance_no_cookie(drom, tmp_path):
    cookie_file, state = drom

    with pytest.raises(DromBalanceError, match="Нет cookie Дрома"):
        fetch_drom_balance(tmp_path / "missing.txt")
    assert state["calls"] == []


# Файл cookie: BOM Блокнота, перенос строки, приставка «cookie:»
@pytest.mark.parametrize("raw, expected", [
    ("ring=abc; login=1", "ring=abc; login=1"),
    ("\ufeffring=abc; login=1\r\n", "ring=abc; login=1"),
    ("cookie: ring=abc; login=1", "ring=abc; login=1"),
    ("ring=abc; lo\ngin=1", "ring=abc; login=1"),
])
def test_read_drom_cookie(tmp_path, raw, expected):
    path = tmp_path / "drom_cookie.txt"
    path.write_bytes(raw.encode("utf-8"))

    assert read_drom_cookie(path) == expected


def test_fetch_drom_balance_bad_cookie(drom, tmp_path):
    cookie_file, state = drom
    cookie_file.write_text("ring=абв", encoding="utf-8")

    with pytest.raises(DromBalanceError, match="недопустимые символы"):
        fetch_drom_balance(cookie_file)

    state["answer"] = requests.exceptions.InvalidHeader("x")
    cookie_file.write_text("ring=abc", encoding="utf-8")
    with pytest.raises(DromBalanceError, match="записан неправильно"):
        fetch_drom_balance(cookie_file)
