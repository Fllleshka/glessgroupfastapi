import os
import logging
import xml.etree.ElementTree as ET

from sqlalchemy.orm import Session
from sqlalchemy import select
from decimal import Decimal
from collections.abc import Callable
from pathlib import Path

from database.models import Products
from services.epc_photos import EPC_SUBFOLDER

ON_REQUEST = "Под Заказ"
SERVICE = "Услуга"
# Состояние новой детали в выгрузке 1С
NEW_STATE = "Новый"

logger = logging.getLogger(__name__)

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

# Схемы из каталога Mazda EPC: позиции, у которых есть обе картинки <id>_1.jpg и <id>_2.jpg
# в подпапке epc папки фото (folder — PHOTOFOLDER). Манифест не читаем — только файлы
def build_epc_index(folder: Path, base_url: str) -> dict[int, list[str]]:
    epc_folder = folder / EPC_SUBFOLDER
    if not epc_folder.is_dir():
        return {}
    result = {}
    for file in sorted(epc_folder.glob("*_1.jpg")):
        number = file.name[:-len("_1.jpg")]
        if not number.isdigit() or not (epc_folder / f"{number}_2.jpg").is_file():
            continue
        result[int(number)] = [f"{base_url}{EPC_SUBFOLDER}/{number}_1.jpg",
                               f"{base_url}{EPC_SUBFOLDER}/{number}_2.jpg"]
    return result

# Схемы EPC для всех позиций без своего фото (Дром)
def epc_for_all(product: Products) -> bool:
    return True

# Схемы EPC только для новых и не «под заказ» (Авито, ВК, 2ГИС)
def epc_for_marketplaces(product: Products) -> bool:
    return product.state == NEW_STATE and product.availability != ON_REQUEST

# Индекс фото со схемами EPC для позиций без своего фото; исходные словари не меняются
def with_epc(photo_index: dict[int, list[str]], epc_index: dict[int, list[str]],
             products: list[Products], allowed: Callable[[Products], bool]) -> dict[int, list[str]]:
    result = {key: list(urls) for key, urls in photo_index.items()}
    for product in products:
        if result.get(product.id_in_1c):
            continue
        if product.id_in_1c in epc_index and allowed(product):
            result[product.id_in_1c] = list(epc_index[product.id_in_1c])
    return result

# Функция добавление позиции
def add_field(offer, tag, value):
    field = ET.SubElement(offer, tag)
    if value is None:
        field.text = ""
    else:
        field.text = str(value)

# Создание файла из дерева
def write_xml(root: ET.Element, path: Path) -> None:
    tmp_path = path.with_suffix(".tmp")
    tree = ET.ElementTree(root)
    tree.write(tmp_path, encoding="UTF-8", xml_declaration=True)
    os.replace(tmp_path, path)

# Приведение к нормальному виду количества
def format_amount(amount: Decimal) -> str:
    return f"{amount.normalize():f}"

# Вывод необходимых записей из таблицы
def load_active_products(session: Session) -> list[Products]:
    query = select(Products).where(Products.lost.is_(False)).order_by(Products.id_in_1c)
    products = list(session.scalars(query))
    return products
