import logging
import math
import re
import io
import xml.etree.ElementTree as ET

from decimal import Decimal, InvalidOperation
from typing import Literal
from collections.abc import Iterator
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic import field_validator, model_validator
from config import get_settings
from services.smb import read_smb_file
from dataclasses import dataclass
from sqlalchemy.orm import Session
from database.models import Products
from sqlalchemy import select, func
from datetime import date

logger = logging.getLogger(__name__)

COMITENT_STATE = "Квитанция комитента"
MIN_SEEDS_SHARE = 0.8

# Итог синхронизации: сколько записей добавлено, обновлено и осталось без изменений
@dataclass(frozen=True)
class SyncProductsResult:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    lost: int = 0

class ProductsSyncAbortedError(Exception):
    """Выгрузка подозрительно мала, синхронизация не выполнена."""

# Модель для базы с деталями
class ProductSeed(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="ignore")

    id_in_1c: int = Field(validation_alias="ID")
    name: str = Field(validation_alias="Наименование", min_length=1)
    tab: str | None = Field(default=None, validation_alias="Вкладка")
    brand: str | None = Field(default=None, validation_alias="Марка")
    model: str | None = Field(default=None, validation_alias="Модель")
    body: str | None = Field(default=None, validation_alias="Кузов")
    years: str | None = Field(default=None, validation_alias="Год")
    engine: str | None = Field(default=None, validation_alias="Двигатель")
    state: Literal["Новый", "Б/У"] = Field(validation_alias="НовыйИли")
    producer: str | None = Field(default=None, validation_alias="Производитель")
    number: str | None = Field(default=None, validation_alias="Номер")
    side: str | None = Field(default=None, validation_alias="L-R")
    front_back: str | None = Field(default=None, validation_alias="F-R")
    amount: Decimal = Field(validation_alias="Количество")
    price: int = Field(validation_alias="Цена")
    availability: str = Field(validation_alias="Наличие")
    description: str | None = Field(default=None, validation_alias="Описание")
    new: str | None = Field(default=None, validation_alias="Новинка")
    name_internet: str | None = Field(default=None, validation_alias="НаименованиеИнтернет")
    up_down: str | None = Field(default=None, validation_alias="ВерхНиз")
    transmission: str | None = Field(default=None, validation_alias="КПП")
    drive: str | None = Field(default=None, validation_alias="WD")
    type_body: str | None = Field(default=None, validation_alias="ВидКузова")
    synonym: str | None = Field(default=None, validation_alias="Синоним")
    bool_comitent: bool = False
    comitent_number: int | None = None

    # Проверка поля на пустоту
    @field_validator("tab", "brand", "model", "body", "years",
                     "engine", "producer", "number", "side", "front_back",
                     "description", "new", "name_internet", "up_down",
                     "transmission", "drive", "type_body", "synonym",
                     mode="before")
    @classmethod
    def empty_to_none(cls, value):
        if isinstance(value, str) and not value.strip() or value == "<>":
            return None
        return value

    # Проверка поля state на квитанцию комитента
    @field_validator('state', mode="before")
    @classmethod
    def state_validation(cls, value):
        if value == COMITENT_STATE:
            return 'Б/У'
        return value

    # Убирание крайней запятой
    @field_validator('model', 'body', 'years', 'engine',
                     mode="after")
    @classmethod
    def del_last_comma(cls, value):
        if value is None:
            return None
        value = value.strip(", ")
        if len(value) == 0:
            return None
        return value

    # Приводим цену в порядок
    @field_validator('price', mode="before")
    @classmethod
    def price_validation(cls, value):
        try:
            value = Decimal(value)
        except InvalidOperation as e:
            raise ValueError(f"Невозможно {value} преобразовать в число") from e
        return math.ceil(value)

    # Определение комиссионного товара
    @model_validator(mode="before")
    @classmethod
    def detect_comitent(cls, data):
        COMITENT_MARK = re.compile(r",?\s*кв\.?\s*(\d+)", re.IGNORECASE)
        number = data.get("Номер", "")
        name = data.get("Наименование", "")

        match = COMITENT_MARK.search(number) or COMITENT_MARK.search(name)
        data["Номер"] = COMITENT_MARK.sub("", number)
        data["bool_comitent"] = data.get(
            "НовыйИли") == COMITENT_STATE or match is not None
        data["comitent_number"] = int(match.group(1)) if match else None

        return data

# Читает выгрузку 1С по одной детали
def read_products(data: bytes) -> Iterator[ProductSeed]:
    for _, elem in ET.iterparse(io.BytesIO(data), events=("end",)):
        if elem.tag != "Элемент":
            continue
        try:
            yield ProductSeed(**elem.attrib)
        except ValidationError as e:
            logger.warning(f"Деталь {elem.get('ID')} пропущена: {e}")
        finally:
            elem.clear()

#  Функция сборщик данных
def sync_products_from_file(session: Session, today: date) -> SyncProductsResult:
    # Подгружаем настройки
    settings = get_settings()
    # Получаем данные из файла
    data = read_smb_file(settings.products_file)
    # Читаем полученные данные
    seeds = list(read_products(data))
    # Отдаем данные на синхронизацию с базой и возвращаем результат в ручку
    return sync_products(session, seeds, today)


# Функция синхронизации данных из xml в базу
def sync_products(session: Session, seeds: list[ProductSeed], today: date) -> SyncProductsResult:
    # Считаем строки в базе
    active_count = session.scalar(select(func.count()).select_from(Products).where(Products.lost.is_(False)))

    if active_count == 0:
        logger.info("База пустая. Запускаем полностью синхронизацию базы")


    # Обработка плохого файла из 1С
    if len(seeds) < MIN_SEEDS_SHARE * active_count:
        raise ProductsSyncAbortedError(f"Файл явно поврежден. Сейчас в файле {len(seeds)}, а в базе {active_count}")


    # Все, кто уже есть в базе, одним запросом: {id_in_1C: Products}
    existing = {product.id_in_1c: product for product in session.scalars(select(Products))}
    # Коллекция для проверки встречали ли мы этот номер
    seen_ids = set()
    created = updated = unchanged = lost = 0
    for seed in seeds:
        # Такой id уже был в файле
        if seed.id_in_1c in seen_ids:
            logger.warning(f"Деталь с {seed.id_in_1c} встречалась уже. Надо бы уточнить...")
            continue
        # Добавляем новую строку в базу
        seen_ids.add(seed.id_in_1c)
        values = seed.model_dump()
        product = existing.pop(seed.id_in_1c, None)
        if product is None:
            session.add(Products(**values, lost = False, last_seen_at = today,
                                first_seen_at = today))
            created += 1
            continue
        # Обновление данных о уже находящийся детали в базе
        # Сравнить поля: какие значения в файле отличаются от базы
        changes = {column: value for column, value in values.items()
                   if getattr(product, column) != value}
        if changes:
            for column, value in changes.items():
                setattr(product, column, value)
            updated += 1
        else:
            unchanged += 1

        # Отметить как найденную
        product.lost = False
        product.last_seen_at = today

    # Деталей, оставшихся в existing, не было в файле — помечаем пропавшими
    for product in existing.values():
        if not product.lost:
            product.lost = True
            lost += 1

    session.commit()
    
    return SyncProductsResult(created=created, updated=updated,
                              unchanged=unchanged, lost=lost)