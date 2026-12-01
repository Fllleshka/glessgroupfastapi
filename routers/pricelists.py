import datetime
import logging
import xml.etree.ElementTree as ET
import tqdm

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from database.engine import get_products_session
from services.drom import create_drom_pricelists
from schemas.modelresponse import DromPricelistsResponse

from functions.database import *
from functions.exportfiles import insertdatesinxmldrom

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
        return DromPricelistsResponse(
            in_stock=in_stock,
            on_request=on_request)
    except OSError as e:
        logger.exception("Не удалось сформировать прайс-листы Дрома")
        raise HTTPException(status_code = 500, detail = str(e)) from e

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


# Ручка для формирования прайс-листа VK
@database.post("/createymlfilevk",
               summary="Формируем прайс лист для группы VK",
               description="Формируются файл: vk.xml<br>Формат следующий:\n\n")
# Декоратор времени выполнения функции
@executiontime
def createymlfilevk():
    # Получаем данные из базы
    dates = selectalldatesfromdatabase()

    # Создаём документ
    root = etree.Element('yml_catalog',
                         date=datetime.datetime.today().strftime(
                             "%Y-%m-%d %H:%M"))
    tree = etree.ElementTree(root)

    # Добавляем заголовочные данные в файл
    offers = indertdefautdatesinvk(root)
    for element in tqdm.tqdm(dates):
        if checkavailability(element) is True and checkproductname(element) is True:
            insertdatesinvk(offers, element)

    # Записываем данные в файл которые в наличии
    with open('exportfiles/vk/vk.xml', 'wb') as file:
        tree.write(file, encoding='UTF-8', xml_declaration=True)
    with open(pathsfiles.pathvkontakte, 'wb') as file:
        tree.write(file, encoding='UTF-8', xml_declaration=True)

    return {
        "result": "Файл успешно создан"}

'''