import logging
from collections.abc import Callable
from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import TypeAdapter
from sqlalchemy.orm import Session

from database.engine import get_balances_session, get_products_session
from routers.auth import require_session
from schemas.modelresponse import (BalanceItem, CommitsBlock, DashboardResponse, NightCheckItem,
                                   PhotosBlock, TaskRunItem)
from services.dashboard import load_balances, load_commits, load_night_checks, load_photos, load_tasks

# Объявление роутера дашборда
dashboard = APIRouter()
# Объявление логгера
logger = logging.getLogger(__name__)


# Функция сборки одного раздела: при ошибке — None и запись в errors, остальные разделы не страдают.
# Проверка по модели тоже внутри try, чтобы кривая строка в базе не уронила всю страницу
def build_section(name: str, model: type, build: Callable[[], object], errors: list[str]):
    try:
        return TypeAdapter(model).validate_python(build())
    except Exception as e:
        logger.exception(f"Дашборд: не удалось собрать раздел {name}")
        errors.append(f"{name}: {type(e).__name__}: {e}")
        return None


@dashboard.get("/dashboard",
               summary="Данные для дашборда директора",
               response_model=DashboardResponse,
               dependencies=[Depends(require_session)],
               description="Всё для страницы local.gless.group одним запросом: задачи по расписанию, ночная "
                           "проверка прайс-листов, балансы рекламных кабинетов, фото за две недели и лента "
                           "коммитов. Только чтение. Раздел, который не удалось собрать, равен null, причина — в errors. "
                           "Нужен вход (cookie из POST /api/v1/auth/login)")
def get_dashboard(balances_session: Session = Depends(get_balances_session),
                  products_session: Session = Depends(get_products_session)):
    now = datetime.now()
    errors: list[str] = []
    return DashboardResponse(
        generated_at=now,
        tasks=build_section("tasks", list[TaskRunItem], lambda: load_tasks(now), errors),
        night_checks=build_section("night_checks", list[NightCheckItem], load_night_checks, errors),
        balances=build_section("balances", list[BalanceItem], lambda: load_balances(balances_session), errors),
        photos=build_section("photos", PhotosBlock, lambda: load_photos(products_session, now), errors),
        commits=build_section("commits", CommitsBlock, lambda: load_commits(now), errors),
        errors=errors,
    )
