import logging
from typing import Literal
from urllib.parse import urlsplit
# Библиотека для работы с HTTP запросами
import requests
# Работа с секретами
from config import get_settings
# Логгер для модуля
logger = logging.getLogger(__name__)

# Сколько звонков запрашиваем за один раз
CALLS_PAGE_SIZE = 1000


# Билайн ответил, но не тем, что ждём (ошибка в теле ответа, не журнал, нет списка звонков)
class BeelineApiError(Exception):
    """Неожиданный ответ API Билайн"""


# Адрес внутреннего API на том же сервере, что и настроенный: метод v3 публичного API
# (/apis/portal/v3) отвечает 500, внутренний /napis/v3 принимает тот же токен
def napi_url(api_url: str) -> str:
    parts = urlsplit(api_url)
    return f"{parts.scheme}://{parts.netloc}/napis/"


# Список звонков в ответе: обычно поле calls, иначе берём первый список объектов с keyId
def _call_list(payload: dict) -> list[dict] | None:
    calls = payload.get("calls")
    if isinstance(calls, list):
        return calls
    for value in payload.values():
        if isinstance(value, list) and value and isinstance(value[0], dict) and "keyId" in value[0]:
            return value
    return None


# Одна страница журнала звонков: (звонки, сколько всего)
def _calls_page(body) -> tuple[list[dict], int]:
    if not isinstance(body, dict):
        raise BeelineApiError("ответ не в формате JSON-объекта")
    payload = body.get("payload", body)
    if "ERROR" in (body.get("ts"), body.get("type")) or not isinstance(payload, dict):
        raise BeelineApiError("Билайн вернул ошибку")
    if payload.get("type") != "LOG":
        raise BeelineApiError(f"вместо журнала звонков получен тип {payload.get('type')}")
    total = payload.get("totalCount")
    if not isinstance(total, int):
        raise BeelineApiError("в ответе нет totalCount")
    calls = _call_list(payload)
    if calls is None and total > 0:
        raise BeelineApiError("в ответе не найден список звонков")
    return calls or [], total


# Все звонки за период (date_from, date_to — UTC вида "2026-12-23T18:00:00.000Z"), постранично
def fetch_calls(date_from: str, date_to: str) -> list[dict]:
    # Подгружаем настройки
    settings = get_settings()
    url = f"{napi_url(settings.beeline_api_url)}v3/statistics/recordsChart"
    headers = {settings.beeline_header_name: settings.beeline_token.get_secret_value()}
    calls: list[dict] = []
    offset = 0
    while True:
        params = {"from": date_from, "to": date_to, "offset": offset, "limit": CALLS_PAGE_SIZE}
        response = requests.get(url, params=params, headers=headers, timeout=60)
        response.raise_for_status()
        page, total = _calls_page(response.json())
        calls += page
        offset += len(page)
        if offset >= total:
            break
        if not page:
            raise BeelineApiError(f"получено звонков {offset} из {total}")
    logger.info(f"Получено звонков из Билайна: {len(calls)} ({date_from} — {date_to})")
    return calls

def set_agent_status(shortnumber: int, status: Literal["ONLINE", "OFFLINE"]) -> str:
    # Подгружаем настройки
    settings = get_settings()
    # Формируем параметры для работы
    url = f"{settings.beeline_api_url}{shortnumber}/agent"
    headers = {settings.beeline_header_name: settings.beeline_token.get_secret_value()}
    params = {'status': status}
    # Выполняем запрос
    response = requests.put(url,
                 params = params,
                 headers = headers,
                 timeout = 10)
    response.raise_for_status()
    # Получаем актуальный статус менеджера
    statusget = requests.get(url,
                             headers=headers,
                             timeout = 10)
    statusget.raise_for_status()
    agent_status = statusget.json()
    logger.info(f"Выполнена настройка менеджера: {shortnumber}. Теперь статус: {agent_status}")
    # Возвращаем статус
    return agent_status