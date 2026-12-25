# Импорт основной библиотеки FastAPI
from fastapi import APIRouter, Depends, HTTPException, Query
# Библиотека для логирования
import logging
# Модуль для работы с сессией базы данных
from sqlalchemy.orm import Session
#  Модуль для работы со временем
from datetime import date, datetime, timedelta

import requests


# Импорт данных из базы
from database.repository import get_manager_by_shortnumber, get_callcenter_managers
from database.engine import get_users_session, get_products_session
from database.task_run import TaskRun
# Импорт модуля выполнения запросов к API Beeline
from services.beeline import set_agent_status, BeelineApiError
# Статистика звонков
from services.call_stats import create_call_stats, card_text, OMSK
# Импорт модуля для работы с файлом графика (excel)
from services.schedule import ScheduleNotFoundError, ScheduleUnavailableError, ScheduleOpenError, MonthNotFoundError
from services.schedule import load_month_schedule, status_for_day
# Модель возврата результата
from schemas.modelresponse import CallCenterResponse, ActivationResponse, ManagerStatusResult, ScheduleResponse
from schemas.modelresponse import CallStatsResponse, ManagerCallStats, MissedCallItem
# Уведомления в Telegram
from services.notifications import notify_callcenter, notify_callcenter_error
from services.notifications import notify_call_stats, notify_call_stats_error

# Объявления роутер колл центра
call_center = APIRouter()
# Объявление логгера
logger = logging.getLogger(__name__)

ACTIVATION_TASK = "Активация менеджеров call-центра"
CALL_STATS_TASK = "Статистика звонков"

# Загружает график месяца и превращает ошибки графика в HTTP-ответы
def get_schedule_or_http_error(year: int, month: int) -> dict[str, list[str]]:
    try:
        return load_month_schedule(year, month)
    except (ScheduleNotFoundError, ScheduleUnavailableError) as e:
        logger.exception("График недоступен")
        raise HTTPException(status_code=503, detail=str(e)) from e
    except ScheduleOpenError as e:
        logger.exception("Не удалось открыть график")
        raise HTTPException(status_code=500, detail=str(e)) from e
    except MonthNotFoundError as e:
        logger.exception("В графике нет нужного месяца")
        raise HTTPException(status_code=404, detail=str(e)) from e

# Ручка для включения сотрудника в колл центре
# Принимаем короткий номер сотрудника
@call_center.post("/inclusion/{user_id}", response_model= CallCenterResponse, summary="Включение сотрудника в call центре")
def online_user_call_center(user_id: int, session: Session = Depends(get_users_session)):
    logger.info(f"Вызван метод [Включение сотрудника в call центре]. Параметр входной: {user_id}")

    resultsearch = get_manager_by_shortnumber(session, user_id)

    if resultsearch is None:
        logger.info(f"Выполнение не может быть завершено. Пользователя: {user_id} не существует в данной системе")
        raise HTTPException(status_code=404, detail="Такого номера нету в Базе Данных")
    try:
        # Включаем менеджера
        agent_status = set_agent_status(user_id, "ONLINE")
    except requests.RequestException as e:
        logger.exception("Выполнение запроса завершилось с ошибкой.")
        raise HTTPException(status_code=502,
                            detail="Сервис Beeline недоступен. Статус не поменялся") from e
    return CallCenterResponse(
        result=True,
        status=agent_status,
        comment="Выполнено")

# Ручка для выключения сотрудника в колл центре
# Принимаем короткий номер сотрудника
@call_center.post("/shutdown/{user_id}", response_model = CallCenterResponse, summary="Выключение сотрудника в call центре")
def offline_user_call_center(user_id: int, session: Session = Depends(get_users_session)):
    logger.info(f"Вызван метод [Выключение сотрудника в call центре]. Параметр входной: {user_id}")

    resultsearch = get_manager_by_shortnumber(session, user_id)

    if resultsearch is None:
        logger.info(f"Выполнение не может быть завершено. Пользователя: {user_id} не существует в данной системе")
        raise HTTPException(status_code=404, detail="Такого номера нету в Базе Данных")
    try:
        # Выключаем менеджера
        agent_status = set_agent_status(user_id, "OFFLINE")
    except requests.RequestException as e:
        logger.exception("Выполнение запроса завершилось с ошибкой.")
        raise HTTPException(status_code=502,
                            detail="Сервис Beeline недоступен. Статус не поменялся") from e
    return CallCenterResponse(
        result=True,
        status=agent_status,
        comment="Выполнено")

# Ручка получения актуальных данных из файла Excel
# Без входных аргументов
@call_center.get("/receivingdatesfromexcel", response_model=ScheduleResponse, summary="Получение данных из Excel")
def receiving_dates_from_excel(year: int | None = None, month: int | None = Query(default=None, ge=1, le=12)):
    today = date.today()
    year = year or today.year
    month = month or today.month
    schedule = get_schedule_or_http_error(year, month)
    logger.info(f"График прочитан: {year}-{month:02d} | сотрудников: {len(schedule)}")
    return ScheduleResponse(
        year=year,
        month=month,
        schedule=schedule)

# Ручка активации менеджеров на сегодня
# Без входных аргументов
@call_center.post("/activatemanagersonday", response_model=ActivationResponse, summary="Активация менеджеров на сегодня")
def activate_managers_on_day(session: Session = Depends(get_users_session)):
    with TaskRun(ACTIVATION_TASK, "00:30") as run:
        # Выясняем текущий день
        today = date.today()

        # Получаем данные из файла
        try:
            schedule = get_schedule_or_http_error(today.year, today.month)
        except HTTPException as e:
            notify_callcenter_error(e.detail)
            run.error(str(e.detail))
            raise

        results = []
        not_in_schedule = []
        for manager in get_callcenter_managers(session):
            # Получаем статус менеджера
            status = status_for_day(schedule, manager.shortname, today.day)
            if status is None:
                logger.warning(f"{manager.shortname} нет в графике")
                not_in_schedule.append(manager.shortname)
            else:
                try:
                    set_agent_status(manager.shortnumber, status)
                    ok = True
                except requests.RequestException:
                    logger.exception(f"Не удалось установить {status} для {manager.shortname}")
                    ok = False
                results.append(ManagerStatusResult(
                    name=manager.shortname,
                    shortnumber=manager.shortnumber,
                    status=status,
                    ok = ok
                ))
        enabled = sum(1 for r in results if r.ok and r.status == "ONLINE")
        disabled = sum(1 for r in results if r.ok and r.status == "OFFLINE")
        errors = sum(1 for r in results if not r.ok)
        logger.info(f"Активация менеджеров завершена: включено: {enabled} | выключено: {disabled} | нет в графике: {len(not_in_schedule)} | ошибок: {errors}")
        notify_callcenter(today, results, not_in_schedule)
        details = (f"Включено: {enabled} · Выключено: {disabled} · "
                   f"Нет в графике: {len(not_in_schedule)} · Ошибок: {errors}")
        run.record("ok" if errors == 0 else "error", details=details)
        return ActivationResponse(
            date=today,
            results=results,
            not_in_schedule=not_in_schedule
        )

# Ручка статистики звонков за день
# day — по Омску, по умолчанию вчера
@call_center.post("/callstats", response_model=CallStatsResponse, summary="Статистика звонков за день",
                  description="Звонки из Билайна за день (по Омску) и за соседние дни — в базу; по дню считаются "
                              "принятые и пропущенные на 6080, пропущенные без перезвона и звонки менеджеров. "
                              "Колонки этого и предыдущего дня пишутся в Google Sheets (лист «Звонки»), "
                              "карточка — в Telegram. notify=false — без карточек в Telegram (и о статистике, "
                              "и об ошибке), для дозаполнения прошлых дней. Запускается ежедневно в 00:15")
def collect_call_stats(day: date | None = None,
                       notify: bool = True,
                       session: Session = Depends(get_products_session),
                       users_session: Session = Depends(get_users_session)):
    with TaskRun(CALL_STATS_TASK, "00:15") as run:
        today = datetime.now(OMSK).date()
        day = day or today - timedelta(days=1)
        if day > today:
            raise HTTPException(status_code=422, detail="День ещё не наступил")
        try:
            stats = create_call_stats(session, day, get_callcenter_managers(users_session))
        except (requests.RequestException, BeelineApiError) as e:
            logger.exception("Статистика звонков не собрана")
            # Текст ошибки requests содержит адрес запроса — наружу его не отдаём
            reason = str(e) if isinstance(e, BeelineApiError) else type(e).__name__
            if notify:
                notify_call_stats_error(f"API Билайн: {reason}")
            run.error(f"API Билайн: {reason}")
            raise HTTPException(status_code=502, detail="Не удалось получить звонки из Билайна") from e

        if notify:
            notify_call_stats(lambda: card_text(stats))
        details = (f"{day:%d.%m.%Y}: в рабочее время {stats.work_total} · принято {stats.work_received} · "
                   f"без перезвона {len(stats.no_callback)}")
        if stats.sheets_error:
            run.error(f"Google Sheets не обновлён: {stats.sheets_error}", details=details)
        else:
            run.ok(details)
        return CallStatsResponse(
            day=stats.day,
            work_total=stats.work_total,
            work_received=stats.work_received,
            work_missed=stats.work_missed,
            work_percent=stats.work_percent,
            off_total=stats.off_total,
            off_received=stats.off_received,
            off_missed=stats.off_missed,
            off_missed_numbers=stats.off_missed_numbers,
            off_called_back=stats.off_called_back,
            no_callback=[MissedCallItem(time=item.time, last_digits=item.last_digits) for item in stats.no_callback],
            managers=[ManagerCallStats(name=m.name,
                                       shortnumber=m.shortnumber,
                                       accepted_6080=m.accepted_6080,
                                       direct_received=m.direct_received,
                                       direct_missed=m.direct_missed,
                                       outgoing_placed=m.outgoing_placed,
                                       outgoing_total=m.outgoing_total,
                                       talk_seconds=m.talk_seconds,
                                       worked=m.worked)
                      for m in stats.managers],
            sheets_error=stats.sheets_error)

