import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database.engine import get_balances_session, get_users_session
from schemas.modelresponse import BalanceResponse
from services.avito_api import fetch_avito_balance, AvitoApiError
from services.balances import save_and_forecast, balance_recipients
from services.notifications import notify_balance, notify_balance_error

# Объявление роутера балансов рекламных кабинетов
balances = APIRouter()
# Объявление логгера
logger = logging.getLogger(__name__)


@balances.post("/balanceavito",
               summary="Баланс аванса Авито",
               response_model=BalanceResponse,
               description="Получает баланс аванса Авито через API, сохраняет в историю, считает средний расход "
                           "за 7 дней и на сколько дней хватит денег; присылает карточку в Telegram")
def balanceavito(session: Session = Depends(get_balances_session),
                 users_session: Session = Depends(get_users_session)):
    recipients = balance_recipients(users_session)
    try:
        amount = fetch_avito_balance()
    except AvitoApiError as e:
        logger.warning(f"Не удалось получить баланс Авито: {e}")
        notify_balance_error("avito", str(e), recipients)
        raise HTTPException(status_code=502, detail=str(e)) from e

    forecast = save_and_forecast(session, "avito", amount, datetime.now())
    logger.info(f"Баланс Авито: {forecast.amount} ₽ | расход в день: {forecast.daily_spend} | "
                f"хватит на: {forecast.days_left} | статус: {forecast.status}")
    notify_balance("avito", forecast, recipients)
    return BalanceResponse(platform="avito",
                           amount=float(forecast.amount),
                           daily_spend=None if forecast.daily_spend is None else float(forecast.daily_spend),
                           days_left=forecast.days_left,
                           status=forecast.status)
