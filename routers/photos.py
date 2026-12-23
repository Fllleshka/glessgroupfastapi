import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from config import get_settings
from database.dashboard_db import log_task_run
from database.engine import databasedir, get_products_session, get_users_session
from database.models import Users
from schemas.modelresponse import (ProcessPhotosResponse, ComparePhotosResponse, PhotoSlotResponse,
                                   WeeklyPhotosResponse, EpcPhotosResponse)
from services.photo_stats import (people_by_sid, save_run, run_uploads, run_card_data, sync_sheets,
                                  week_bounds, week_label, week_summary, save_week, write_week, UNKNOWN)
from services.photos import (process_inbox, compare_photos, sync_photos, write_compare_excel, connect_folders,
                             load_state, save_state, PhotoFolderError, COMPARE_FILE)
from services.notifications import (notify_photos, notify_broken_photo, notify_photos_compare,
                                    notify_photos_sync, notify_photos_error, photos_report_link,
                                    notify_weekly_photos, notify_epc_photos, notify_epc_photos_error)
from services.epc_photos import create_epc_photos, EpcCatalogError

# Объявление роутера фото товаров
photos = APIRouter()
# Объявление логгера
logger = logging.getLogger(__name__)

# Состояние между разборами: битые фото и была ли уже ошибка доступа к папкам
STATE_FILE = databasedir / "photos_state.json"
# Разбор и синхронизация пишут в одни папки — одновременно не запускаем
photos_lock = threading.Lock()
# Название задачи на дашборде
EPC_TASK = "Схемы из каталога Mazda EPC"


# Функция записи запуска задачи по расписанию в базу дашборда
def _log_run(task_name: str, schedule_time: str, started: str, status: str,
             details: str | None = None, error_message: str | None = None) -> None:
    log_task_run(
        task_name=task_name,
        schedule_time=schedule_time,
        started_at=started,
        finished_at=datetime.now().isoformat(),
        status=status,
        details=details,
        error_message=error_message,
    )


# Папки на 215 (MAIN1CFOLDER, в ней 1–5 и папка для разбора) и на 35 (PHOTOFOLDER, папки сайта)
def photo_folders() -> tuple[Path, Path]:
    settings = get_settings()
    if not settings.main1c_folder:
        raise HTTPException(status_code=500, detail="В .env не задан MAIN1CFOLDER")
    return Path(settings.main1c_folder), Path(settings.photos_folder)


def take_lock() -> None:
    if not photos_lock.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="Работа с фото уже идёт, попробуйте позже")


@photos.post("/processphotos",
             summary="Разбор папки «фото товара для выгрузки на сайт»",
             response_model=ProcessPhotosResponse,
             description="Каждая папка-номер: до 5 фото (по имени файла) → 1920×1080, <номер>.jpg в папки 1–5 "
                         "на 215 и на 35, исходная папка удаляется. Откладываются: имя не номер, пустые, "
                         "изменённые меньше 10 минут назад, с битым фото. Кто загрузил (владелец файлов → "
                         "сотрудник по SID) пишется в базу и в Google Sheets (лист «Фотографии»). Карточка в "
                         "Telegram — только если что-то разобрано. Запускается каждый час")
def processphotos(session: Session = Depends(get_products_session),
                  users_session: Session = Depends(get_users_session)):
    main, site = photo_folders()
    take_lock()
    try:
        state = load_state(STATE_FILE)
        now = datetime.now()
        try:
            connect_folders(main, site)
            report, broken_state = process_inbox(main, site, state.get("broken", {}), now)
        except (PhotoFolderError, OSError) as e:
            logger.warning(f"Разбор фото не выполнен: {e}")
            # О недоступной папке пишем один раз, а не каждый час
            if not state.get("error"):
                notify_photos_error("Фото товаров: разбор не выполнен", str(e))
                save_state(STATE_FILE, {**state, "error": True})
            raise HTTPException(status_code=502, detail=str(e)) from e
        save_state(STATE_FILE, {"broken": broken_state, "error": False})
        # Учёт: сначала база, потом таблица (там же дописываются прошлые незаписанные разборы)
        owners, people = {}, []
        if report.uploads:
            run = save_run(session, report.uploads, people_by_sid(users_session.scalars(select(Users))), now)
            owners, people = run_card_data(run_uploads(session, run))
        sheets_error = sync_sheets(session)
    finally:
        photos_lock.release()

    logger.info(f"Разбор фото: обработано {len(report.processed)} ({report.photos} фото), "
                f"отложено {len(report.skipped)}, ошибок записи {len(report.errors)}")
    if report.skipped:
        logger.info("Фото отложены до следующего разбора: " +
                    "; ".join(f"{name} — {reason}" for name, reason in report.skipped))
    for number, reason in report.errors:
        logger.warning(f"Фото {number}: не удалось записать: {reason}")
    notify_photos(report, owners, people, sheets_error)
    for alert in report.broken:
        notify_broken_photo(alert)
    return ProcessPhotosResponse(processed=len(report.processed),
                                 photos=report.photos,
                                 skipped=len(report.skipped),
                                 errors=len(report.errors),
                                 sheets_written=sheets_error is None)


@photos.post("/weeklyphotos",
             summary="Недельная сводка загрузки фото",
             response_model=WeeklyPhotosResponse,
             description="Последняя закончившаяся неделя (суббота 00:00 — пятница 24:00): кто сколько фото "
                         "загрузил. Сохраняет в базу, пишет строку в Google Sheets (лист «Фотографии», блок "
                         "с M1, с границами), счётчики блока «ФИО — количество» переводит на текущую неделю "
                         "и присылает карточку с ненайденными учётками. Повторный запуск за ту же "
                         "неделю перезаписывает её. Запускается по субботам в 02:10")
def weeklyphotos(session: Session = Depends(get_products_session)):
    take_lock()
    try:
        sync_sheets(session)
        now = datetime.now()
        start, end = week_bounds(now)
        summary = week_summary(session, start, end)
        save_week(session, summary)
        # Блок 2 таблицы начинает новую неделю: фото с субботы 00:00 до сейчас
        current = week_summary(session, end, now)
        sheets_error = write_week(summary, current=current, moment=now)
    finally:
        photos_lock.release()

    label = week_label(start, end)
    logger.info(f"Фото за неделю {label}: всего {summary.total}, неопределено {summary.unknown_photos}")
    notify_weekly_photos(summary, label, sheets_error)
    people = dict(summary.people)
    if summary.unknown_photos:
        people[UNKNOWN] = summary.unknown_photos
    return WeeklyPhotosResponse(week_start=start.date(),
                                week_end=(end - timedelta(days=1)).date(),
                                total=summary.total,
                                people=people,
                                sheets_written=sheets_error is None)


@photos.post("/comparephotos",
             summary="Сравнение фото на 215 и на 35",
             response_model=ComparePhotosResponse,
             description="Сравнивает папки 1–5 на 215 (главная) и на 35 по имени и размеру файлов. "
                         "sync=false (по умолчанию) — только отчёт: карточка в Telegram и comparephotos.xlsx "
                         "в папке прайс-листов. sync=true — ещё и приводит 35 к виду 215: имена в нижний "
                         "регистр на обеих машинах, недостающее и отличающееся копирует с 215, "
                         "лишнее удаляет с 35")
def comparephotos(sync: bool = False):
    main, site = photo_folders()
    take_lock()
    try:
        connect_folders(main, site)
        results = sync_photos(main, site) if sync else None
        diffs = compare_photos(main, site)
    except (PhotoFolderError, OSError) as e:
        logger.warning(f"Сравнение фото не выполнено: {e}")
        notify_photos_error("Сравнение фото 215 ↔ 35 не выполнено", str(e))
        raise HTTPException(status_code=502, detail=str(e)) from e
    finally:
        photos_lock.release()

    total = sum(diff.total for diff in diffs)
    report_link = None
    if total:
        try:
            write_compare_excel(diffs, Path(get_settings().pricelists_folder) / COMPARE_FILE)
            report_link = photos_report_link(COMPARE_FILE)
        except OSError as e:
            logger.warning(f"Не удалось сохранить {COMPARE_FILE}: {e}")

    logger.info(f"Сравнение фото 215 ↔ 35 (sync={sync}): расхождений {total}")
    if sync:
        notify_photos_sync(results, diffs, report_link)
    else:
        notify_photos_compare(diffs, report_link)
    return ComparePhotosResponse(synced=sync,
                                 differences=total,
                                 folders=[PhotoSlotResponse(slot=diff.slot,
                                                            only_main=len(diff.only_main),
                                                            only_site=len(diff.only_site),
                                                            different=len(diff.different),
                                                            wrong_case=len(diff.wrong_case))
                                          for diff in diffs])



@photos.post("/epcphotos",
             summary="Схемы из каталога Mazda EPC для позиций без фото",
             response_model=EpcPhotosResponse,
             description="Для активных позиций (кроме услуг) без своего фото, но с номером, рисует две картинки "
                         "из каталога Mazda EPC: обрезку вокруг детали и схему целиком. Кладёт их в папку epc "
                         "внутри PHOTOFOLDER (<номер 1С>_1.jpg и <номер 1С>_2.jpg); у позиций, чьи фото "
                         "появились или которые пропали из 1С, картинки удаляет. Готовые не перерисовывает. "
                         "Карточка с итогом приходит в Telegram каждый раз. Запускается ежедневно в 00:45")
def epcphotos(session: Session = Depends(get_products_session)):
    started = datetime.now().isoformat()
    try:
        report = create_epc_photos(session)
    except EpcCatalogError as e:
        logger.warning(f"Схемы EPC не созданы: {e}")
        notify_epc_photos_error(str(e))
        _log_run(EPC_TASK, "00:45", started, "error", error_message=str(e))
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception as e:
        logger.exception("Схемы EPC не созданы")
        notify_epc_photos_error(f"{type(e).__name__}: {e}")
        _log_run(EPC_TASK, "00:45", started, "error", error_message=f"{type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}") from e

    logger.info(f"Схемы EPC: создано {report.created}, удалено {report.removed}, оставлено {report.kept}, "
                f"не найдено {report.not_found}, ошибок {len(report.errors)}")
    for line in report.errors:
        logger.warning(f"Схема EPC {line}")
    notify_epc_photos(report)
    _log_run(EPC_TASK, "00:45", started, "ok",
             details=f"Создано: {report.created} · Удалено: {report.removed} · "
                     f"Не найдено: {report.not_found} · Ошибок: {len(report.errors)}")
    return EpcPhotosResponse(created=report.created,
                             removed=report.removed,
                             kept=report.kept,
                             not_found=report.not_found,
                             pending=report.pending,
                             waiting=report.waiting,
                             total=report.total,
                             errors=report.errors)
