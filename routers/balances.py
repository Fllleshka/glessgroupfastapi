import logging
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database.dashboard_db import log_run
from database.engine import get_balances_session, get_users_session
from schemas.modelresponse import BalanceResponse
from services.avito_api import fetch_avito_balance
from services.drom_balance import fetch_drom_balance
from services.yandex_direct import fetch_yandex_direct_balance
from services.balances import save_and_forecast, balance_recipients, BalanceSourceError
from services.notifications import notify_balance, notify_balance_error

# Объявление роутера балансов рекламных кабинетов
balances = APIRouter()
# Объявление логгера
logger = logging.getLogger(__name__)

# Название задачи и время запуска по расписанию для каждой площадки
BALANCE_TASKS = {
    "avito": ("Проверка баланса Авито", "11:00"),
    "drom": ("Проверка баланса Дром", "11:05"),
    "yandex_direct": ("Проверка баланса Яндекс Директ", "11:10"),
}


# Общий порядок для всех площадок: баланс → история и прогноз → уведомление → ответ
def check_balance(platform: str, fetch: Callable[[], Decimal],
                  session: Session, users_session: Session) -> BalanceResponse:
    started = datetime.now().isoformat()
    task_name, schedule_time = BALANCE_TASKS[platform]
    recipients = balance_recipients(users_session)
    try:
        amount = fetch()
    except BalanceSourceError as e:
        logger.warning(f"Не удалось получить баланс {platform}: {e}")
        notify_balance_error(platform, str(e), recipients)
        log_run(task_name, schedule_time, started, "error", error_message=str(e))
        raise HTTPException(status_code=502, detail=str(e)) from e

    forecast = save_and_forecast(session, platform, amount, datetime.now())
    logger.info(f"Баланс {platform}: {forecast.amount} ₽ | расход в день: {forecast.daily_spend} | "
                f"хватит на: {forecast.days_left} | статус: {forecast.status}")
    notify_balance(platform, forecast, recipients)
    # Суммы в дашборд не пишем: история балансов лежит в balances.sqlite3
    log_run(task_name, schedule_time, started, "ok", details="Баланс получен")
    return BalanceResponse(platform=platform,
                           amount=round(forecast.amount),
                           daily_spend=None if forecast.daily_spend is None else round(forecast.daily_spend),
                           days_left=forecast.days_left,
                           status=forecast.status)


@balances.post("/balanceavito",
               summary="Баланс аванса Авито",
               response_model=BalanceResponse,
               description="Получает баланс аванса Авито через API, сохраняет в историю, считает средний расход "
                           "за 7 дней и на сколько дней хватит денег; присылает карточку в Telegram")
def balanceavito(session: Session = Depends(get_balances_session),
                 users_session: Session = Depends(get_users_session)):
    return check_balance("avito", fetch_avito_balance, session, users_session)


@balances.post("/balancedrom",
               summary="Баланс кабинета Дрома",
               response_model=BalanceResponse,
               description="Открывает кабинет Дрома (baza.drom.ru/personal) с сохранённой сессией из "
                           "databasedata/drom_cookie.txt и берёт баланс со страницы; дальше — как у Авито")
def balancedrom(session: Session = Depends(get_balances_session),
                users_session: Session = Depends(get_users_session)):
    return check_balance("drom", fetch_drom_balance, session, users_session)


@balances.post("/balanceyandexdirect",
               summary="Баланс общего счёта Яндекс Директа",
               response_model=BalanceResponse,
               description="Получает баланс общего счёта через API Директа (Live 4, AccountManagement.Get) "
                           "с токеном YANDEXDIRECTTOKEN; дальше — как у Авито")
def balanceyandexdirect(session: Session = Depends(get_balances_session),
                        users_session: Session = Depends(get_users_session)):
    return check_balance("yandex_direct", fetch_yandex_direct_balance, session, users_session)
