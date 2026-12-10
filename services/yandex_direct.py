from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import requests

from config import get_settings
from services.balances import BalanceSourceError

# API Директа версии Live 4: баланс общего счёта отдаёт только он (AccountManagement, операция Get)
DIRECT_API_URL = "https://api.direct.yandex.ru/live/v4/json/"
DIRECT_TIMEOUT = 20


# Ошибка API Директа; текст без токена, его можно показывать и отправлять
class YandexDirectError(BalanceSourceError):
    pass


# Баланс общего счёта в рублях (сумма по всем общим счетам логина, обычно он один)
def fetch_yandex_direct_balance() -> Decimal:
    settings = get_settings()
    if settings.yandex_direct_token is None:
        raise YandexDirectError("В .env не задан YANDEXDIRECTTOKEN")
    body = {"method": "AccountManagement",
            "token": settings.yandex_direct_token.get_secret_value(),
            "locale": "ru",
            "param": {"Action": "Get", "SelectionCriteria": {}}}
    try:
        response = requests.post(DIRECT_API_URL, json=body, timeout=DIRECT_TIMEOUT)
    except requests.RequestException as e:
        raise YandexDirectError(f"Яндекс Директ не ответил: {type(e).__name__}") from None
    if not response.ok:
        raise YandexDirectError(f"Яндекс Директ ответил HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError:
        raise YandexDirectError("Яндекс Директ вернул не JSON") from None

    # Ошибки API приходят с HTTP 200: error_code, error_str, error_detail
    if "error_code" in data:
        detail = f" ({data['error_detail']})" if data.get("error_detail") else ""
        raise YandexDirectError(f"Яндекс Директ: {data.get('error_str', 'ошибка')}{detail}, код {data['error_code']}")

    accounts = (data.get("data") or {}).get("Accounts") or []
    if not accounts:
        raise YandexDirectError("В ответе Яндекс Директа нет общего счёта")
    try:
        amount = sum((Decimal(str(account["Amount"])) for account in accounts), Decimal(0))
    except (KeyError, InvalidOperation):
        raise YandexDirectError("Не смог разобрать баланс в ответе Яндекс Директа") from None
    return amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
