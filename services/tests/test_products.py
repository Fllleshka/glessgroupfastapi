import pytest

import xml.etree.ElementTree as ET
from pydantic import ValidationError
from sqlalchemy import select, func
from datetime import date

from services.products import ProductSeed, sync_products, ProductsSyncAbortedError
from services.products import read_products
from database.models import Products
from services.tests.factories import make_product

# Словарь атрибутов
def make_attributes(overrides: dict | None = None) -> dict:
    attributes = {
        "ID": "100",
        "Наименование": "Ступица передняя",
        "НовыйИли": "Новый",
        "Количество": "1",
        "Цена": "1000",
        "Наличие": "В наличии",
    }

    attributes.update(overrides or {})
    return attributes

# Тест цены
@pytest.mark.parametrize("price, expected", [("1000", 1000),
                                             ("1081.79", 1082),
                                             ("1110.9", 1111),
                                             ("0", 0)])
def test_price(price, expected):
    product = ProductSeed(**make_attributes({"Цена": price}))
    assert product.price == expected

# Тест неверной цены
@pytest.mark.parametrize("price", ["abc", "190,1", "12hhsaje.8"])
def test_price_invalid(price):
    with pytest.raises(ValidationError):
        ProductSeed(**make_attributes({"Цена": price}))

# Тест на пустые значения
@pytest.mark.parametrize("field, attribute, raw", [("brand", "Марка", ""),
                                                   ("engine", "Двигатель", "   "),
                                                   ("side", "L-R", ""),
                                                   ("tab", "Вкладка", "<>"),
                                                   ("number", "Номер", ""),])
def test_empty_to_none(field: str, attribute: str, raw: str):
    product = ProductSeed(**make_attributes({attribute: raw}))
    assert getattr(product, field) is None

# Тест на последнюю запятую
@pytest.mark.parametrize(   "field, attribute, raw, expected",[
                            ("model", "Модель", "CX-7,", "CX-7"),
                            ("body", "Кузов", "ER,", "ER"),
                            ("years", "Год", "2006-2012,", "2006-2012"),
                            ("engine", "Двигатель", "4HG1,AJ,", "4HG1,AJ"),
                            ("model", "Модель", ",", None)])
def test_trailing_comma(field: str, attribute: str, raw: str, expected: str | None):
    product = ProductSeed(**make_attributes({attribute: raw}))
    assert getattr(product, field) == expected

# Тест для разбора квитанции комитента
@pytest.mark.parametrize(   "overrides, state, number, bool_comitent, comitent_number",[
                            ({"НовыйИли": "Б/У", "Номер": "ABC-1"}, "Б/У", "ABC-1", False, None),
                            ({"НовыйИли": "Квитанция комитента", "Номер": "ZY08-13-970C кв.757"}, "Б/У", "ZY08-13-970C", True, 757),
                            ({"НовыйИли": "Квитанция комитента", "Номер": "BS4J-51-077, кв.685"}, "Б/У", "BS4J-51-077", True, 685),
                            ({"НовыйИли": "Квитанция комитента", "Номер": "F201-13-970"}, "Б/У", "F201-13-970", True, None),
                            ({"НовыйИли": "Б/У", "Номер": "FP05 кв.700"}, "Б/У", "FP05", True, 700),
                            ({"Наименование": "Амортизатор, кв.688", "Номер": "D462"}, "Новый", "D462", True, 688)
                            ])
def test_comitent(overrides: dict, state: str, number: str, bool_comitent: bool, comitent_number: int | None):
    product = ProductSeed(**make_attributes(overrides))
    assert product.state == state
    assert product.number == number
    assert product.bool_comitent is bool_comitent
    assert product.comitent_number == comitent_number

# Создаем небольшой файлик эмитирующий файл из 1С
def make_xml(*elements: str) -> bytes:
    body = "\n".join(f"  <Элемент {element}/>" for element in elements)
    text = f'<?xml version="1.0" encoding="windows-1251"?>\n<Товары>\n{body}\n</Товары>'
    return text.encode("cp1251")

# Тест на чтение строк из файла
def test_read_products():
    first_product = 'ID="1" Наименование="Абсорбер, BJ, б/у" НовыйИли="Б/У" Количество="1" Цена="1400" Наличие="В наличии"'
    second_product = 'ID="2" Наименование="Абсорбер, GF, б/у" НовыйИли="Б/У" Количество="1" Цена="1400" Наличие="В наличии"'
    data = make_xml(first_product, second_product)
    products = list(read_products(data))
    assert len(products) == 2
    assert products[0].id_in_1c == 1
    assert products[1].id_in_1c == 2
    assert products[0].name == "Абсорбер, BJ, б/у"
    assert products[1].name == "Абсорбер, GF, б/у"
    assert products[0].price == 1400
    assert products[1].price == 1400

# Тест на битые детали
def test_read_products_skips_invalid():
    first_product = 'ID="1" Наименование="Абсорбер, BJ, б/у" НовыйИли="Б/У" Количество="1" Цена="1400" Наличие="В наличии"'
    second_product = 'ID="2" Наименование="Абсорбер, GF, б/у" НовыйИли="Б/У" Количество="1" Цена="abc" Наличие="В наличии"'
    third_product = 'ID="3" Наименование="Абсорбер, GJ, б/у" НовыйИли="Б/У" Количество="1" Цена="1800" Наличие="В наличии"'
    data = make_xml(first_product, second_product, third_product)
    products = list(read_products(data))

    assert len(products) == 2
    assert products[0].id_in_1c == 1
    assert products[1].id_in_1c == 3
    assert products[0].name == "Абсорбер, BJ, б/у"
    assert products[1].name == "Абсорбер, GJ, б/у"
    assert products[0].price == 1400
    assert products[1].price == 1800

# Тест на сломанный xml
def test_read_products_broken_xml():
    first_product = 'ID="1" Наименование="Абсорбер, BJ, б/у" НовыйИли="Б/У" Количество="1" Цена="1400" Наличие="В наличии"'[:30]
    data = make_xml(first_product)
    with pytest.raises(ET.ParseError):
        list(read_products(data))

# Вспомогательная функция для заполнения базы данных
def make_seed(id_in_1c: int, overrides: dict | None = None) -> ProductSeed:
    attr = make_attributes({"ID": str(id_in_1c), **(overrides or {})})
    return ProductSeed(**attr)

# Тестирование разбора xml файла
def test_sync_first_load(products_session):
    seeds = [make_seed(1), make_seed(2)]
    result = sync_products(products_session, seeds, date(2026, 11, 1))
    assert result.created == 2
    assert result.updated == 0
    assert result.unchanged == 0
    assert result.lost == 0

    query = select(func.count()).select_from(Products)
    assert products_session.scalar(query) == 2

# Новая позиция получает дату первого появления, уже существующая — не меняется
def test_sync_first_seen(products_session):
    products_session.add(make_product({"id_in_1c": 1, "last_seen_at": date(2026, 11, 1)}))
    products_session.commit()

    sync_products(products_session, [make_seed(1), make_seed(2)], date(2026, 12, 21))

    old = products_session.scalar(select(Products).where(Products.id_in_1c == 1))
    new = products_session.scalar(select(Products).where(Products.id_in_1c == 2))
    assert old.first_seen_at is None
    assert new.first_seen_at == date(2026, 12, 21)

# Тестирование повторной загрузки одних и тех же данных
def test_sync_repeat(products_session):
    seeds = [make_seed(3), make_seed(4)]
    sync_products(products_session, seeds, date(2026, 11, 1))
    new_seeds = [make_seed(3), make_seed(4)]
    result = sync_products(products_session, new_seeds, date(2026, 11, 2))

    assert result.created == 0
    assert result.updated == 0
    assert result.unchanged == 2
    assert result.lost == 0

    query = select(func.count()).select_from(Products)
    assert products_session.scalar(query) == 2

# Тестирование изменений в строках в базе данных
def test_sync_updated(products_session):
    seeds = [make_seed(3, {"Цена": "4000"}), make_seed(4)]
    sync_products(products_session, seeds, date(2026, 11, 1))
    new_seeds = [make_seed(3, {"Цена": "2000"}), make_seed(4)]
    result_sync = sync_products(products_session, new_seeds, date(2026, 11, 2))

    assert result_sync.created == 0
    assert result_sync.updated == 1
    assert result_sync.unchanged == 1
    assert result_sync.lost == 0

    query = select(Products).where(Products.id_in_1c == 3)
    product = products_session.scalar(query)
    assert product.price == 2000

# Тестирование удаленных строк
def test_sync_lost(products_session):

    seeds = [make_seed(i) for i in range(1, 6)]
    sync_products(products_session, seeds, date(2026, 11, 1))
    new_seeds = [make_seed(i) for i in range(1, 5)]
    result_sync = sync_products(products_session, new_seeds, date(2026, 11, 2))

    assert result_sync.created == 0
    assert result_sync.updated == 0
    assert result_sync.unchanged == 4
    assert result_sync.lost == 1

    query = select(func.count()).select_from(Products)
    assert products_session.scalar(query) == 5

    query = select(Products).where(Products.id_in_1c == 5)
    product = products_session.scalar(query)
    assert product.lost is True
    assert product.last_seen_at == date(2026, 11, 1)

# Тестирование возвращенных строк
def test_sync_returned(products_session):

    seeds = [make_seed(i) for i in range(1, 6)]
    sync_products(products_session, seeds, date(2026, 11, 1))
    new_seeds = [make_seed(i) for i in range(1, 5)]
    sync_products(products_session, new_seeds, date(2026, 11, 2))
    new_seeds_second = [make_seed(i) for i in range(1, 6)]
    result_sync_second = sync_products(products_session, new_seeds_second, date(2026, 11, 3))

    assert result_sync_second.created == 0
    assert result_sync_second.updated == 0
    assert result_sync_second.unchanged == 5
    assert result_sync_second.lost == 0

    query = select(Products).where(Products.id_in_1c == 5)
    product = products_session.scalar(query)
    assert product.lost is False
    assert product.last_seen_at == date(2026, 11, 3)

# Тестирование дублированных строк
def test_sync_duplicate(products_session):

    seeds = [make_seed(1), make_seed(1, {"Цена": "5000"})]
    result_seeds = sync_products(products_session, seeds, date(2026, 11, 1))
    assert result_seeds.created == 1
    assert result_seeds.updated == 0
    assert result_seeds.unchanged == 0
    assert result_seeds.lost == 0

    query = select(func.count()).select_from(Products)
    assert products_session.scalar(query) == 1

    query = select(Products).where(Products.id_in_1c == 1)
    product = products_session.scalar(query)
    assert product.price == 1000

# Тестирование неполной выгрузки
def test_sync_aborted(products_session):

    seeds = [make_seed(i) for i in range(1, 11)]
    sync_products(products_session, seeds, date(2026, 11, 1))

    new_seeds = [make_seed(i) for i in range(1, 3)]
    with pytest.raises(ProductsSyncAbortedError):
        sync_products(products_session, new_seeds, date(2026, 11, 2))

    query = select(func.count()).select_from(Products)
    assert products_session.scalar(query) == 10

    query = select(func.count()).select_from(Products).where(Products.lost.is_(True))
    assert products_session.scalar(query) == 0
