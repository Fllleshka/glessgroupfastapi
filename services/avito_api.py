from decimal import Decimal, ROUND_HALF_UP

import requests

from config import get_settings
from services.balances import BalanceSourceError

AVITO_API_URL = "https://api.avito.ru"
AVITO_TIMEOUT = 20


# Ошибка API Авито; текст без ключей и токенов, его можно показывать и отправлять
class AvitoApiError(BalanceSourceError):
    pass


# Запрос к API Авито с понятной ошибкой
def avito_request(path: str, **kwargs) -> dict:
    try:
        response = requests.post(f"{AVITO_API_URL}{path}", timeout=AVITO_TIMEOUT, **kwargs)
    except requests.RequestException as e:
        raise AvitoApiError(f"Авито не ответил: {type(e).__name__}") from None
    if not response.ok:
        raise AvitoApiError(f"Авито ответил HTTP {response.status_code} на {path}")
    try:
        return response.json()
    except ValueError:
        raise AvitoApiError(f"Авито вернул не JSON на {path}") from None


# Токен по ключам приложения (client_credentials)
def get_avito_token(client_id: str, client_secret: str) -> str:
    data = avito_request("/token/", data={"grant_type": "client_credentials",
                                          "client_id": client_id,
                                          "client_secret": client_secret})
    if "access_token" not in data:
        raise AvitoApiError("Авито не выдал токен")
    return f"{data.get('token_type', 'Bearer')} {data['access_token']}"


# Баланс аванса (сервис CPA, «Целевые действия»); Авито отдаёт копейки, округляем до рублей
def get_avito_cpa_balance(token: str) -> Decimal:
    data = avito_request("/cpa/v3/balanceInfo",
                         headers={"Authorization": token, "X-Source": "GlessGroupAPI"},
                         json={})
    if "balance" not in data:
        raise AvitoApiError("В ответе Авито нет баланса")
    return (Decimal(data["balance"]) / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


# Баланс аванса Авито в рублях
def fetch_avito_balance() -> Decimal:
    settings = get_settings()
    if settings.avito_client_id is None or settings.avito_client_secret is None:
        raise AvitoApiError("В .env не заданы AVITOAUTORIZATIONID и AVITOAUTORIZATIONSECRET")
    token = get_avito_token(settings.avito_client_id.get_secret_value(),
                            settings.avito_client_secret.get_secret_value())
    return get_avito_cpa_balance(token)
