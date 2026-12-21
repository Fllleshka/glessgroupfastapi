import logging
from datetime import datetime
from xml.etree import ElementTree as ET
from sqlalchemy.orm import Session
from pathlib import Path

from database.models import Products
from services.pricelists import add_field, build_photo_index, write_xml, load_active_products
from services.pricelist_texts import INITIAL_PHRASE, NO_DESCRIPTION_PHRASE, END_PHRASE
from services.pricelists import SERVICE, ON_REQUEST
from services.pricelists import build_epc_index, with_epc, epc_for_marketplaces
from config import get_settings

DOUBLEGIS_FILE = "2gisoutputinstock.yml"
CONTRACT_PRODUCER = "Контракт"
CONTRACT_VENDOR = "MAZDA"

logger = logging.getLogger(__name__)

# Функция создания позиции в прайс-листе
def build_2gis_offer(product: Products, photo_urls: list[str]) -> ET.Element:
    # Номер в 1С
    offer = ET.Element("offer", id=str(product.id_in_1c), available="true")
    # Название
    add_field(offer, "name", product.name)
    # Производитель
    if product.producer == CONTRACT_PRODUCER:
        vendor = CONTRACT_VENDOR
    else:
        vendor = product.producer
    if vendor:
        add_field(offer, "vendor", vendor)
    # Цена
    add_field(offer, "price", product.price)
    # currencyId
    add_field(offer, "currencyId", "RUB")
    # categoryId
    add_field(offer, "categoryId", "1")
    # Фотографии
    for photo_url in photo_urls:
        add_field(offer, "picture", photo_url)
    # Описание
    if product.description is None:
        if product.number is None:
            text_description = f"{INITIAL_PHRASE}{NO_DESCRIPTION_PHRASE}{END_PHRASE}"
        else:
            text_description = f"{product.number}\n{INITIAL_PHRASE}{NO_DESCRIPTION_PHRASE}{END_PHRASE}"
    else:
        if product.number is None:
            text_description = f"{INITIAL_PHRASE}{product.description}{END_PHRASE}"
        else:
            text_description = f"{product.number}\n{INITIAL_PHRASE}{product.description}{END_PHRASE}"
    add_field(offer, "description", text_description)
    return offer


# Функция сборки прайс-листа
def build_2gis_pricelist(products: list[Products],
                        photo_index: dict[int, list[str]],
                        generated_at: datetime) -> ET.Element:

    generated_price = generated_at.strftime("%Y-%m-%d %H:%M")
    pricelist = ET.Element("yml_catalog", date=generated_price)
    # Вставляем магазин
    shop = ET.SubElement(pricelist, 'shop')
    # Вставляем название магазина и его адрес в интренете
    name = ET.SubElement(shop, 'name')
    name.text = "Gless Group"
    company = ET.SubElement(shop, 'company')
    company.text = "Gless Group"
    url = ET.SubElement(shop, 'url')
    url.text = "https://gless.group/"
    currencies = ET.SubElement(shop, 'currencies')
    ET.SubElement(currencies, 'currency', id='RUB', rate="1")
    categories = ET.SubElement(shop, 'categories')
    category = ET.SubElement(categories, 'category', id="1")
    category.text = "Автозапчасти"

    offers = ET.SubElement(shop, 'offers')
    for product in products:
        if SERVICE in product.name:
            continue
        if product.availability == ON_REQUEST:
            continue
        photos = photo_index.get(product.id_in_1c, [])
        offer = build_2gis_offer(product, photos)
        offers.append(offer)
    return pricelist

# Функция сборщика прайс-листа
def create_2gis_pricelist(session: Session, generated_at: datetime) -> int:
    settings = get_settings()
    photos_index = build_photo_index(Path(settings.photos_folder), settings.photos_url)
    products = load_active_products(session)
    photos_index = with_epc(photos_index, build_epc_index(Path(settings.photos_folder), settings.photos_url),
                            products, epc_for_marketplaces)
    pricelist = build_2gis_pricelist(products, photos_index, generated_at)
    path_folder = Path(settings.pricelists_folder)
    path = path_folder / DOUBLEGIS_FILE
    write_xml(pricelist, path)
    return len(pricelist.find("shop/offers"))


