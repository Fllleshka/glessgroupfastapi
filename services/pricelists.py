import os
import logging
import xml.etree.ElementTree as ET

from sqlalchemy.orm import Session
from sqlalchemy import select
from decimal import Decimal
from pathlib import Path

from database.models import Products

ON_REQUEST = "Под Заказ"
SERVICE = "Услуга"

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
