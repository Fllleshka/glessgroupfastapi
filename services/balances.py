from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from database.models import BalanceHistory, Users

# За сколько дней считаем средний расход
BALANCE_HISTORY_DAYS = 7
# Сколько дней должно хватать денег; меньше или столько же — пора пополнять
BALANCE_LOW_DAYS = 3
# Минимальный промежуток между первой и последней проверкой, чтобы считать расход (в днях)
BALANCE_MIN_SPAN_DAYS = 0.5
# Сотрудники (ключ USER_<KEY>_… из .env), которым кроме администратора приходят балансы
BALANCE_USER_KEYS: tuple[str, ...] = ("SEKACHEV",)

BalanceStatus = Literal["ok", "low", "unknown"]


# Не удалось получить баланс площадки; текст без секретов, его можно показывать и отправлять
class BalanceSourceError(Exception):
    pass


# Итог проверки баланса
@dataclass(frozen=True)
class BalanceForecast:
    amount: Decimal
    daily_spend: Decimal | None
    days_left: int | None
    day_change: Decimal | None
    status: BalanceStatus


# Средний расход и прогноз по истории.
# history — прошлые проверки (время, баланс) по возрастанию времени, amount — баланс сейчас.
# Расход — сумма уменьшений баланса между соседними проверками; пополнения расходом не считаются.
def balance_forecast(history: list[tuple[datetime, Decimal]], amount: Decimal, now: datetime) -> BalanceForecast:
    day_change = amount - history[-1][1] if history else None

    since = now - timedelta(days=BALANCE_HISTORY_DAYS)
    points = [(moment, value) for moment, value in history if moment >= since] + [(now, amount)]
    span_days = Decimal((points[-1][0] - points[0][0]).total_seconds()) / Decimal(86400)
    if len(points) < 2 or span_days < Decimal(str(BALANCE_MIN_SPAN_DAYS)):
        return BalanceForecast(amount, None, None, day_change, "unknown")

    spent = sum((max(prev - cur, Decimal(0)) for (_, prev), (_, cur) in zip(points, points[1:])), Decimal(0))
    daily_spend = (spent / span_days).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    if daily_spend <= 0:
        return BalanceForecast(amount, Decimal(0), None, day_change, "ok")

    days_left = int(amount // daily_spend)
    status: BalanceStatus = "low" if days_left <= BALANCE_LOW_DAYS else "ok"
    return BalanceForecast(amount, daily_spend, days_left, day_change, status)


# Считает прогноз по прошлой истории и сохраняет текущую проверку
def save_and_forecast(session: Session, platform: str, amount: Decimal, now: datetime) -> BalanceForecast:
    query = (select(BalanceHistory.checked_at, BalanceHistory.amount)
             .where(BalanceHistory.platform == platform,
                    BalanceHistory.checked_at < now)
             .order_by(BalanceHistory.checked_at))
    history = [(row.checked_at, Decimal(row.amount)) for row in session.execute(query)]
    forecast = balance_forecast(history, amount, now)
    session.add(BalanceHistory(platform=platform, checked_at=now, amount=amount))
    session.commit()
    return forecast


# Telegram ID сотрудников из BALANCE_USER_KEYS (администратор добавляется при отправке)
def balance_recipients(session: Session) -> list[int]:
    if not BALANCE_USER_KEYS:
        return []
    query = select(Users.telegramid).where(Users.key.in_(BALANCE_USER_KEYS), Users.telegramid.is_not(None))
    return list(session.scalars(query))
