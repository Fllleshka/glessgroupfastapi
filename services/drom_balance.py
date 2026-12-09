import html
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

import requests

from database.engine import databasedir
from services.balances import BalanceSourceError

DROM_PERSONAL_URL = "https://baza.drom.ru/personal/"
# Строка cookie из браузера после входа в кабинет (Request Headers → cookie). Файл не в репозитории.
DROM_COOKIE_FILE = databasedir / "drom_cookie.txt"
DROM_TIMEOUT = 20
DROM_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
DROM_BALANCE_PATTERN = re.compile(r'personal-balance-info__balance"[^>]*>([^<]*)<')
DROM_SESSION_EXPIRED = f"Сессия Дрома истекла — войди в кабинет и обнови cookie в {DROM_COOKIE_FILE.name}"


class DromBalanceError(BalanceSourceError):
    pass


# Баланс из HTML страницы кабинета: «4 421.90<i>₽</i>» → 4422 (берём текст до первого тега)
def parse_drom_balance(page: str) -> Decimal:
    match = DROM_BALANCE_PATTERN.search(page)
    if match is None:
        raise DromBalanceError("Не нашёл баланс на странице кабинета Дрома")
    text = html.unescape(match.group(1))
    text = re.sub(r"[^0-9.,-]", "", text).replace(",", ".")
    try:
        return Decimal(text).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise DromBalanceError("Не смог разобрать баланс на странице Дрома") from None


# Строка cookie из файла: без BOM Блокнота, переносов строк и приставки «cookie:», если её скопировали
def read_drom_cookie(cookie_file: Path) -> str:
    try:
        text = cookie_file.read_text(encoding="utf-8-sig")
    except OSError:
        return ""
    cookie = "".join(line.strip() for line in text.splitlines()).strip()
    if cookie.lower().startswith("cookie:"):
        cookie = cookie[len("cookie:"):].strip()
    return cookie


# Баланс кабинета Дрома в рублях по сохранённой сессии
def fetch_drom_balance(cookie_file: Path = DROM_COOKIE_FILE) -> Decimal:
    cookie = read_drom_cookie(cookie_file)
    if not cookie:
        raise DromBalanceError(f"Нет cookie Дрома: положи строку cookie в {cookie_file}")
    try:
        cookie.encode("latin-1")
    except UnicodeEncodeError:
        raise DromBalanceError(f"В {cookie_file.name} есть недопустимые символы (русские буквы?) — "
                               f"скопируй значение cookie заново") from None
    try:
        response = requests.get(DROM_PERSONAL_URL, timeout=DROM_TIMEOUT, allow_redirects=False,
                                headers={"Cookie": cookie, "User-Agent": DROM_USER_AGENT})
    except requests.exceptions.InvalidHeader:
        raise DromBalanceError(f"Cookie в {cookie_file.name} записан неправильно — скопируй значение заново") from None
    except requests.RequestException as e:
        raise DromBalanceError(f"Дром не ответил: {type(e).__name__}") from None
    # Без действующей сессии Дром перенаправляет на страницу входа
    if response.is_redirect or response.status_code in (301, 302, 303, 307, 308):
        raise DromBalanceError(DROM_SESSION_EXPIRED)
    if not response.ok:
        raise DromBalanceError(f"Дром ответил HTTP {response.status_code}")
    if "personal-balance-info" not in response.text:
        raise DromBalanceError(DROM_SESSION_EXPIRED)
    return parse_drom_balance(response.text)
