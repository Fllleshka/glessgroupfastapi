import datetime
import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database.engine import get_products_session
from services.doublegis import create_2gis_pricelist, DOUBLEGIS_FILE
from services.drom import create_drom_pricelists, DROM_IN_STOCK_FILE, DROM_ON_REQUEST_FILE
from services.vk import create_vk_pricelist, VK_FILE
from services.avito import create_avito_pricelist, AVITO_FILE, AVITO_TOFIX_FILE
from services.notifications import notify_pricelist, notify_pricelist_error, format_count
from schemas.modelresponse import DromPricelistsResponse, PricelistsResponse, AvitoPricelistsResponse


# Объявления роутер для работы с прайс-листами
pricelists = APIRouter()
# Объявление логгера
logger = logging.getLogger(__name__)

@pricelists.post("/createpricelistdrom",
                 summary="Формируем прайс листы для Дрома",
                 response_model=DromPricelistsResponse,
                 description="Формируются два файла: Прайс лист в наличии : dromoutputinstock.xml; прайс лист под заказ: dromoutputonrequest.xml")
def createpricelistdrom(session: Session = Depends(get_products_session)):
    try:
        in_stock, on_request = create_drom_pricelists(session, datetime.datetime.now())
        logger.info(f"Прайс-листы Дрома сформированы: в наличии: {in_stock} | под заказ: {on_request}")
        notify_pricelist("Прайс-листы Дрома обновлены",
                         [DROM_IN_STOCK_FILE, DROM_ON_REQUEST_FILE],
                         [f"В наличии: {format_count(in_stock)}", f"Под заказ: {format_count(on_request)}"])
        return DromPricelistsResponse(
            in_stock=in_stock,
            on_request=on_request)
    except OSError as e:
        logger.exception("Не удалось сформировать прайс-листы Дрома")
        notify_pricelist_error("Прайс-листы Дрома НЕ сформированы", [DROM_IN_STOCK_FILE, DROM_ON_REQUEST_FILE], str(e))
        raise HTTPException(status_code=500, detail=str(e)) from e

@pricelists.post("/createpricelistvk",
                 summary="Формируем прайс лист для Вконтакте",
                 response_model=PricelistsResponse,
                 description="Формируется файл прайс листа с позициями в наличии vkontakte.xml")
def createpricelistvk(session: Session = Depends(get_products_session)):
    try:
        offers = create_vk_pricelist(session, datetime.datetime.now())
        logger.info(f"Прайс-лист ВК сформирован: {offers} позиций")
        notify_pricelist("Прайс-лист ВК обновлён", [VK_FILE], [f"Позиций: {format_count(offers)}"])
        return PricelistsResponse(
            offers=offers,
        )
    except OSError as e:
        logger.exception("Не удалось сформировать прайс-лист ВК")
        notify_pricelist_error("Прайс-лист ВК НЕ сформирован", [VK_FILE], str(e))
        raise HTTPException(status_code=500, detail=str(e)) from e

@pricelists.post("/createpricelist2gis",
                 summary="Формируем прайс лист для 2ГИС",
                 response_model=PricelistsResponse,
                 description="Формируется файл прайс листа с позициями в наличии 2gisoutputinstock.yml")
def createpricelist2gis(session: Session = Depends(get_products_session)):
    try:
        offers = create_2gis_pricelist(session, datetime.datetime.now())
        logger.info(f"Прайс-лист 2ГИС сформирован: {offers} позиций")
        notify_pricelist("Прайс-лист 2ГИС обновлён", [DOUBLEGIS_FILE], [f"Позиций: {format_count(offers)}"])
        return PricelistsResponse(
            offers=offers,
        )
    except OSError as e:
        logger.exception("Не удалось сформировать прайс-лист 2ГИС")
        notify_pricelist_error("Прайс-лист 2ГИС НЕ сформирован", [DOUBLEGIS_FILE], str(e))
        raise HTTPException(status_code=500, detail=str(e)) from e

@pricelists.post("/createpricelistavito",
                 summary="Формируем прайс лист для Авито",
                 response_model=AvitoPricelistsResponse,
                 description="Формируются два файла: прайс лист в наличии avitooutputinstock_new.xml "
                             "и список позиций на исправление avitooutputinstock_tofix_new.xlsx")
def createpricelistavito(session: Session = Depends(get_products_session)):
    try:
        offers, to_fix = create_avito_pricelist(session)
        logger.info(f"Прайс-лист Авито сформирован: {offers} позиций, {to_fix} на исправление")
        notify_pricelist("Прайс-лист Авито обновлён",
                         [AVITO_FILE, AVITO_TOFIX_FILE],
                         [f"Позиций: {format_count(offers)}",
                          f"На исправление: {format_count(to_fix)} → {AVITO_TOFIX_FILE}"])
        return AvitoPricelistsResponse(
            offers=offers,
            to_fix=to_fix,
        )
    except OSError as e:
        logger.exception("Не удалось сформировать прайс-лист Авито")
        notify_pricelist_error("Прайс-лист Авито НЕ сформирован", [AVITO_FILE], str(e))
        raise HTTPException(status_code=500, detail=str(e)) from e

'''
# Ручка для формирования прайс-листа Авито
@database.post("/createxmlfileavito",
               summary="Формируем прайс лист для Авито",
               description="Формируются файл: avitooutputinstock.xml")
# Декоратор времени выполнения функции
@executiontime
def createxmlfileavito():

    # Получаем данные из БД
    dates = selectalldatesfromdatabase()

    # Создаём документ
    root = ET.Element('Ads', formatVersion="3", target="Avito.ru",
                      date = datetime.datetime.today().strftime("%Y-%m-%d %H:%M"))
    tree = ET.ElementTree(root)
    for element in tqdm.tqdm(dates):
        if checkavailability(element) is True and checkproductname(element) is True:
            insertdatesinxmlavito(root, element)

    # Записываем данные в файл которые в наличии
    with open('exportfiles/avito/avitooutputinstock.xml', 'wb') as file:
        tree.write(file, encoding='UTF-8', xml_declaration=True)
    with open(pathsfiles.pathtoavito, 'wb') as file:
        tree.write(file, encoding='UTF-8', xml_declaration=True)

    return {
         "result": "Файл успешно создан"}


# Ручка для формирования прайс-листа 2gis
@database.post("/createymlfiledoublegis",
               summary="Формируем прайс лист для 2гис",
               description="Формируются файл: 2gis.yml")
# Декоратор времени выполнения функции
@executiontime
def createymlfiledoublegis():
    # Получаем данные из базы
    dates = selectalldatesfromdatabase()

    # Создаём документ
    root = etree.Element('yml_catalog',
                         date = datetime.datetime.today().strftime("%Y-%m-%d %H:%M"))
    tree = etree.ElementTree(root)

    # Добавляем заголовочные данные в файл
    offers = indertdefautdatesin2gis(root)
    for element in tqdm.tqdm(dates):
        if checkavailability(element) is True and checkproductname(element) is True:
            insertdatesin2gis(offers, element)

    # Записываем данные в файл которые в наличии
    with open('exportfiles/2gis/2gis.yml', 'wb') as file:
        tree.write(file, encoding='UTF-8', xml_declaration=True,
                   doctype='<!DOCTYPE yml_catalog SYSTEM "shops.dtd">')
    with open(pathsfiles.pathdoublegis, 'wb') as file:
        tree.write(file, encoding='UTF-8', xml_declaration=True,
                   doctype='<!DOCTYPE yml_catalog SYSTEM "shops.dtd">')

    return {
         "result": "Файл успешно создан"}
'''