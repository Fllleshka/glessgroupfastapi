import datetime
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database.engine import get_products_session
from database.dashboard_db import log_night_check, log_task_run
from services.doublegis import create_2gis_pricelist, DOUBLEGIS_FILE
from services.drom import create_drom_pricelists, DROM_IN_STOCK_FILE, DROM_ON_REQUEST_FILE
from services.vk import create_vk_pricelist, VK_FILE
from services.avito import create_avito_pricelist, AVITO_FILE, AVITO_TOFIX_FILE
from services.notifications import notify_pricelist, notify_pricelist_error, format_count, notify_freshness
from services.freshness import age_hours, check_files, check_status, stale_files
from schemas.modelresponse import (DromPricelistsResponse, PricelistsResponse, AvitoPricelistsResponse,
                                   CheckPricelistsResponse, FileCheckResponse)


# Объявления роутер для работы с прайс-листами
pricelists = APIRouter()
# Объявление логгера
logger = logging.getLogger(__name__)

DROM_TASK = "Обновление прайс-листа Дром"
AVITO_TASK = "Обновление прайс-листа Авито"
VK_TASK = "Обновление прайс-листа ВК"
DOUBLEGIS_TASK = "Обновление прайс-листа 2ГИС"
NIGHT_CHECK_TASK = "Ночная проверка файлов"


# Функция записи запуска ручки в базу дашборда
def _log_run(task_name: str, schedule_time: str, started: str, status: str,
             details: str | None = None, error_message: str | None = None) -> None:
    log_task_run(
        task_name=task_name,
        schedule_time=schedule_time,
        started_at=started,
        finished_at=datetime.datetime.now().isoformat(),
        status=status,
        details=details,
        error_message=error_message,
    )


@pricelists.post("/createpricelistdrom",
                 summary="Формируем прайс листы для Дрома",
                 response_model=DromPricelistsResponse,
                 description="Формируются два файла: Прайс лист в наличии : dromoutputinstock.xml; прайс лист под заказ: dromoutputonrequest.xml")
def createpricelistdrom(session: Session = Depends(get_products_session)):
    started = datetime.datetime.now().isoformat()
    try:
        in_stock, on_request = create_drom_pricelists(session, datetime.datetime.now())
        logger.info(f"Прайс-листы Дрома сформированы: в наличии: {in_stock} | под заказ: {on_request}")
        notify_pricelist("Прайс-листы Дрома обновлены",
                         [DROM_IN_STOCK_FILE, DROM_ON_REQUEST_FILE],
                         [f"В наличии: {format_count(in_stock)}", f"Под заказ: {format_count(on_request)}"])
        _log_run(DROM_TASK, "01:00", started, "ok", details=f"В наличии: {in_stock} | Под заказ: {on_request}")
        return DromPricelistsResponse(
            in_stock=in_stock,
            on_request=on_request)
    except OSError as e:
        logger.exception("Не удалось сформировать прайс-листы Дрома")
        notify_pricelist_error("Прайс-листы Дрома НЕ сформированы", [DROM_IN_STOCK_FILE, DROM_ON_REQUEST_FILE], str(e))
        _log_run(DROM_TASK, "01:00", started, "error", error_message=str(e))
        raise HTTPException(status_code=500, detail=str(e)) from e

@pricelists.post("/createpricelistvk",
                 summary="Формируем прайс лист для Вконтакте",
                 response_model=PricelistsResponse,
                 description="Формируется файл прайс листа с позициями в наличии vkontakte.xml")
def createpricelistvk(session: Session = Depends(get_products_session)):
    started = datetime.datetime.now().isoformat()
    try:
        offers = create_vk_pricelist(session, datetime.datetime.now())
        logger.info(f"Прайс-лист ВК сформирован: {offers} позиций")
        notify_pricelist("Прайс-лист ВК обновлён", [VK_FILE], [f"Позиций: {format_count(offers)}"])
        _log_run(VK_TASK, "01:20", started, "ok", details=f"Позиций: {offers}")
        return PricelistsResponse(
            offers=offers,
        )
    except OSError as e:
        logger.exception("Не удалось сформировать прайс-лист ВК")
        notify_pricelist_error("Прайс-лист ВК НЕ сформирован", [VK_FILE], str(e))
        _log_run(VK_TASK, "01:20", started, "error", error_message=str(e))
        raise HTTPException(status_code=500, detail=str(e)) from e

@pricelists.post("/createpricelist2gis",
                 summary="Формируем прайс лист для 2ГИС",
                 response_model=PricelistsResponse,
                 description="Формируется файл прайс листа с позициями в наличии 2gisoutputinstock.yml")
def createpricelist2gis(session: Session = Depends(get_products_session)):
    started = datetime.datetime.now().isoformat()
    try:
        offers = create_2gis_pricelist(session, datetime.datetime.now())
        logger.info(f"Прайс-лист 2ГИС сформирован: {offers} позиций")
        notify_pricelist("Прайс-лист 2ГИС обновлён", [DOUBLEGIS_FILE], [f"Позиций: {format_count(offers)}"])
        _log_run(DOUBLEGIS_TASK, "01:30", started, "ok", details=f"Позиций: {offers}")
        return PricelistsResponse(
            offers=offers,
        )
    except OSError as e:
        logger.exception("Не удалось сформировать прайс-лист 2ГИС")
        notify_pricelist_error("Прайс-лист 2ГИС НЕ сформирован", [DOUBLEGIS_FILE], str(e))
        _log_run(DOUBLEGIS_TASK, "01:30", started, "error", error_message=str(e))
        raise HTTPException(status_code=500, detail=str(e)) from e

@pricelists.post("/createpricelistavito",
                 summary="Формируем прайс лист для Авито",
                 response_model=AvitoPricelistsResponse,
                 description="Формируются два файла: прайс лист в наличии avitooutputinstock.xml "
                             "и список позиций на исправление avitooutputinstock_tofix.xlsx")
def createpricelistavito(session: Session = Depends(get_products_session)):
    started = datetime.datetime.now().isoformat()
    try:
        offers, to_fix = create_avito_pricelist(session)
        logger.info(f"Прайс-лист Авито сформирован: {offers} позиций, {to_fix} на исправление")
        notify_pricelist("Прайс-лист Авито обновлён",
                         [AVITO_FILE, AVITO_TOFIX_FILE],
                         [f"Позиций: {format_count(offers)}",
                          f"На исправление: {format_count(to_fix)} → {AVITO_TOFIX_FILE}"])
        _log_run(AVITO_TASK, "01:10", started, "ok", details=f"Позиций: {offers} | На исправление: {to_fix}")
        return AvitoPricelistsResponse(
            offers=offers,
            to_fix=to_fix,
        )
    except OSError as e:
        logger.exception("Не удалось сформировать прайс-лист Авито")
        notify_pricelist_error("Прайс-лист Авито НЕ сформирован", [AVITO_FILE], str(e))
        _log_run(AVITO_TASK, "01:10", started, "error", error_message=str(e))
        raise HTTPException(status_code=500, detail=str(e)) from e


@pricelists.post("/checkpricelists",
                 summary="Ночная проверка: обновились ли выгрузка 1С и прайс-листы",
                 response_model=CheckPricelistsResponse,
                 description="Ничего не запускает: смотрит время изменения выгрузки 1С (PRODUCTSFILE, по SMB) "
                             "и шести файлов в папке прайс-листов. Изменён больше суток назад, нет файла или "
                             "нет доступа — файл не обновился, приходит карточка в Telegram. Всё обновилось — "
                             "только строка в журнале. Результат пишется в базу дашборда. Запускается в 02:00")
def checkpricelists():
    now = datetime.datetime.now()
    checks = check_files()
    stale = stale_files(checks, now)
    if stale:
        for check in stale:
            reason = ("файла нет" if check.missing else check.error or
                      f"изменён {check.modified:%d.%m.%Y %H:%M}")
            logger.warning(f"Ночная проверка: {check.title} не обновился — {reason}")
        notify_freshness(stale, len(checks), now)
    logger.info(f"Ночная проверка файлов: проверено {len(checks)}, не обновилось {len(stale)}")
    # Одно время на весь пакет: дашборд выбирает последний пакет по checked_at
    checked_at = now.isoformat(timespec="seconds")
    for check in checks:
        log_night_check(check.title, check_status(check, now), age_hours(check, now), checked_at=checked_at)
    details = f"Проверено: {len(checks)} · Не обновилось: {len(stale)}"
    if stale:
        details += f" | {', '.join(c.title for c in stale)}"
    _log_run(NIGHT_CHECK_TASK, "02:00", now.isoformat(), "error" if stale else "ok", details=details)
    return CheckPricelistsResponse(checked=len(checks),
                                   stale=len(stale),
                                   files=[FileCheckResponse(file=check.title,
                                                            modified=check.modified,
                                                            fresh=check.is_fresh(now),
                                                            error="файла нет" if check.missing else check.error)
                                          for check in checks])
