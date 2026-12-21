import logging
from datetime import datetime
import xml.etree.ElementTree as ET
from pathlib import Path
from sqlalchemy.orm import Session

from config import get_settings
from database.models import Products
from services.pricelist_texts import VK_NO_DESCRIPTION
from services.pricelists import build_photo_index, add_field, write_xml
from services.pricelists import format_amount, load_active_products
from services.pricelists import SERVICE, ON_REQUEST
from services.pricelists import build_epc_index, with_epc, epc_for_marketplaces

VK_FILE = "vkontakte.xml"
VK_MAX_OFFERS = 15000
VK_MIN_DESCRIPTION = 16
CONTRACT_PRODUCER = "Контракт"
CONTRACT_VENDOR = "MAZDA"

logger = logging.getLogger(__name__)

# Функция создания позиций в прайс листе
def build_vk_offer(product: Products, photo_urls: list[str]) -> ET.Element:
    # Номер в 1С
    offer = ET.Element("offer", id = str(product.id_in_1c), available = "true")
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
    # Количество штук
    add_field(offer, "count", format_amount(product.amount))
    # Фотографии
    for photo_url in photo_urls:
        add_field(offer, "picture", photo_url)
    # Описание
    # 1. Текст: из 1С без пробелов по краям или заглушка
    if product.description is None:
        description = VK_NO_DESCRIPTION
    else:
        description = product.description.strip()
    # 2. Каталожный номер: в описание, а не в param (у ВК лимит 50 значений на свойство)
    if product.number:
        description += f"\nКаталожный номер: {product.number}"
    # 3. Длина: ВК требует больше 15 символов, короткое дополняем названием
    if len(description) < VK_MIN_DESCRIPTION:
        description = f"{product.name} {description}"
    add_field(offer, "description", description)
    # currencyId
    add_field(offer, "currencyId",  "RUB")
    # categoryId
    add_field(offer, "categoryId", "1")
    # Состояние
    state = ET.SubElement(offer, "param", name = "Состояние")
    state.text = product.state
    return offer

# Функция сборки прайс-листа
def build_vk_pricelist( products: list[Products],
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
        photos = photo_index.get(product.id_in_1c, [])
        if SERVICE in product.name:
            continue
        if product.availability == ON_REQUEST:
            continue
        if not photos:
            continue
        if len(offers) >= VK_MAX_OFFERS:
            logger.warning(f"Прайс ВК обрезан до {VK_MAX_OFFERS} позиций: лимит ВКонтакте")
            break
        offer = build_vk_offer(product, photos)
        offers.append(offer)
    return pricelist

# Функция сборщика прайс-листа
def create_vk_pricelist(session: Session, generated_at: datetime) -> int:
    settings = get_settings()
    photos_index = build_photo_index(Path(settings.photos_folder), settings.photos_url)

    products = load_active_products(session)
    photos_index = with_epc(photos_index, build_epc_index(Path(settings.photos_folder), settings.photos_url),
                            products, epc_for_marketplaces)
    pricelist = build_vk_pricelist(products, photos_index, generated_at)
    path_folder = Path(settings.pricelists_folder)
    path = path_folder / VK_FILE
    write_xml(pricelist, path)
    return len(pricelist.find("shop/offers"))

