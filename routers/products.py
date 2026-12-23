import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from datetime import date, datetime
import xml.etree.ElementTree as ET

from database.dashboard_db import log_run
from database.engine import get_products_session
from services.products import sync_products_from_file, ProductsSyncAbortedError
from schemas.modelresponse import SyncProductsResponse
from services.smb import SmbFileNotFoundError, SmbUnavailableError
from services.notifications import notify_products, notify_products_error


# Объявления роутера
products = APIRouter()
# Объявление логгера
logger = logging.getLogger(__name__)

SYNC_TASK = "Выгрузка 1С в базу"

# Ручка актуализации данных в базу из файла выгрузки 1С
@products.post("/syncproducts",
               response_model=SyncProductsResponse,
               summary="Импорт данных из файла tovar_out_new.xml")
def syncproducts(session: Session = Depends(get_products_session)):
    started = datetime.now().isoformat()
    today = date.today()
    try:
        result = sync_products_from_file(session, today)
        logger.info(f"Выгрузка 1С загружена в базу: создано: {result.created} | изменено: {result.updated} | без изменений: {result.unchanged} | пропало: {result.lost}")
        notify_products(result.created, result.updated, result.unchanged, result.lost)
        log_run(SYNC_TASK, "00:00", started, "ok",
                details=f"Создано: {result.created} · Изменено: {result.updated} · "
                        f"Без изменений: {result.unchanged} · Пропало: {result.lost}")
        return result
    except (SmbFileNotFoundError, SmbUnavailableError) as e:
        logger.exception("Файл с данными из 1С недоступен")
        notify_products_error("1С: файл выгрузки недоступен", str(e))
        log_run(SYNC_TASK, "00:00", started, "error", error_message=str(e))
        raise HTTPException(status_code=503, detail=str(e)) from e
    except ProductsSyncAbortedError as e:
        logger.exception("Синхронизация отменена: в выгрузке слишком мало деталей")
        notify_products_error("1С: синхронизация отменена", str(e), icon="⚠️")
        log_run(SYNC_TASK, "00:00", started, "error", error_message=str(e))
        raise HTTPException(status_code=409, detail=str(e)) from e
    except ET.ParseError as e:
        logger.exception("Ошибка в файле из 1С")
        notify_products_error("1С: ошибка в файле выгрузки", str(e))
        log_run(SYNC_TASK, "00:00", started, "error", error_message=str(e))
        raise HTTPException(status_code=500, detail=str(e)) from e