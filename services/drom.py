import xml.etree.ElementTree as ET
import os
from datetime import datetime
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.orm import Session
from config import get_settings

from database.models import Products
from services.pricelist_texts import INITIAL_PHRASE, NO_DESCRIPTION_PHRASE, END_PHRASE
from services.pricelist_texts import SUPPLIER_NAME, SUPPLIER_INN, SUPPLIER_ADDRESS


DROM_IN_STOCK_FILE = "dromoutputinstock_new.xml"
DROM_ON_REQUEST_FILE = "dromoutputonrequest_new.xml"
ON_REQUEST = "Под Заказ"
SERVICE = "Услуга"

# Функция обхода папки с вычисления путей до фото
def build_photo_index(folder: Path, base_url: str) -> dict[int, list[str]]:
    result = {}
    for subfolder in sorted(folder.iterdir()):
        if subfolder.is_dir() is False:
            continue
        for file in sorted(subfolder.iterdir()):
            # Проверка на расширение
            if file.suffix.lower() != ".jpg":
                continue
            # Проверка на цифры в названии
            if file.stem.isdigit() is not True:
                continue
            # Ключ
            key = int(file.stem)
            # url картинки
            url = f"{base_url}{subfolder.name}/{file.name}"
            # Запись в результат
            if key not in result:
                result[key] = []
            result[key].append(url)
    return result

# Функция добавление позиции
def add_field(offer, tag, value):
    field = ET.SubElement(offer, tag)
    if value is None:
        field.text = ""
    else:
        field.text = str(value)

# Функция создания позиции в прайс-листе
def build_offer(product: Products, photo_urls: list[str]) -> ET.Element:
    # Добавляем дочерный элемент
    offer = ET.Element("offer")
    # Номер в 1С
    add_field(offer, "Артикул", product.id_in_1c)
    # Название товара в 1С
    add_field(offer, "Наименование_товара", product.name)
    # Состояние новый или б/у
    add_field(offer, "Новый_БУ", product.state)
    # Марка производителя
    add_field(offer, "Марка", product.brand)
    # Модели автомобилей
    add_field(offer, "Модель", product.model)
    # Кузова автомобилей
    add_field(offer, "Кузов", product.body)
    # Каталожный номер автомобилей
    add_field(offer, "Номер", product.number)
    # Двигатели автомобилей
    add_field(offer, "Двигатель", product.engine)
    # Года автомобилей
    add_field(offer, "Год", product.years)
    # Производитель
    add_field(offer, "Производитель", product.producer)
    # Сторона автомобиля
    add_field(offer, "L-R", product.side)
    # Перед/зад автомобиля
    add_field(offer, "F-R", product.front_back)
    # Количество штук
    add_field(offer, "Количество", f"{product.amount.normalize():f}")
    # Цена
    if product.availability == ON_REQUEST:
        realprice = 0
    else:
        realprice = product.price
    add_field(offer, "Цена", realprice)
    # Наличие
    add_field(offer, "Наличие", product.availability)
    # Описание
    if product.description is None:
        text_description = f"{INITIAL_PHRASE}{NO_DESCRIPTION_PHRASE}{END_PHRASE}"
    else:
        text_description = f"{INITIAL_PHRASE}{product.description}{END_PHRASE}"
    add_field(offer, "Описание", text_description)
    # Фотографии
    add_field(offer, "Ссылка_на_фото", ",".join(photo_urls))
    # Условие добавления данных при формировании прайс-листа под заказ
    if product.availability == ON_REQUEST:
        add_field(offer, "supplier", SUPPLIER_NAME)
        add_field(offer, "supplier_inn", SUPPLIER_INN)
        add_field(offer, "sklad", SUPPLIER_ADDRESS)
        add_field(offer, "supplier_art", product.id_in_1c)
    return offer

# Функция сборки прайс листов (в наличии, под заказ)
def build_drom_pricelists(products: list[Products],
                          photo_index: dict[int, list[str]],
                          generated_at: datetime)\
                          -> tuple[ET.Element, ET.Element]:
    generated_price = generated_at.strftime("%Y-%m-%d %H:%M")
    request_pricelist = ET.Element("offers", date = generated_price)
    in_stock_pricelist = ET.Element("offers", date = generated_price)

    for product in products:
        if SERVICE in product.name:
            continue
        photos = photo_index.get(product.id_in_1c, [])
        offer = build_offer(product, photos)
        if product.availability == ON_REQUEST:
            request_pricelist.append(offer)
        else:
            in_stock_pricelist.append(offer)

    return in_stock_pricelist, request_pricelist


# Создание файла из дерева
def write_xml(root: ET.Element, path: Path) -> None:
    tmp_path = path.with_suffix(".tmp")
    tree = ET.ElementTree(root)
    tree.write(tmp_path, encoding="UTF-8", xml_declaration=True)
    os.replace(tmp_path, path)

# Функция сборщика прайс-листов
def create_drom_pricelists(session: Session, generated_at: datetime) -> tuple[int, int]:
    settings = get_settings()
    photos_index = build_photo_index(Path(settings.photos_folder), settings.photos_url)
    query = select(Products).where(Products.lost.is_(False)).order_by(Products.id_in_1c)
    products = list(session.scalars(query))
    in_stock, on_request = build_drom_pricelists(products, photos_index, generated_at)
    path_folder = Path(settings.pricelists_folder)
    path_in_stock = path_folder / DROM_IN_STOCK_FILE
    write_xml(in_stock, path_in_stock)
    path_on_request = path_folder / DROM_ON_REQUEST_FILE
    write_xml(on_request, path_on_request)
    return len(in_stock), len(on_request)

