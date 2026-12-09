import pytest

from services.avito import AVITO_NEW, AVITO_USED, AVITO_DEFAULT_BRAND

from services.avito import avito_condition
from services.avito import avito_title
from services.avito import clean_oem
from services.avito import avito_oem
from services.avito import normalize_brand
from services.avito import load_avito_brands
from services.avito import avito_brand
from services.avito import avito_category
from services.avito import avito_description
from services.avito import build_avito_offer
from services.avito import build_avito_pricelist
from services.avito import write_avito_tofix
from services.avito import AvitoFix
from services.avito import FIX_NO_OEM_NEW, FIX_NO_OEM_USED, FIX_OEM_CLEANED, FIX_DEFAULT_CATEGORY, FIX_BRAND_NOT_FOUND, FIX_TITLE_CUT
from services.avito import AVITO_TOFIX_HEADER
from services.pricelist_texts import INITIAL_PHRASE, END_PHRASE, NO_DESCRIPTION_PHRASE, MAJOR_RENOVATION
from services.tests import factories
from openpyxl import load_workbook
from services.avito import avito_name_key
from services.avito import build_avito_tab_index

# Тестирование преобразование состояния в формат нужный в прайс-листе
@pytest.mark.parametrize("state, expected",
                         [("Новый", AVITO_NEW),
                          ("Б/У", AVITO_USED),
                          ("Другое", "Другое")])
def test_avito_condition(state: str,expected: str):
    condition = avito_condition(state)
    assert condition == expected

# Тестирование формирования заголовка объявления
@pytest.mark.parametrize("name, expected",
                         [("Абсорбер, DE, б/у", "Абсорбер, DE, б/у"),
                          ("Суппорт передний, GE, GF, CP, BJ 4WD, R, на восстановление, б/у", "Суппорт передний, GE, GF, CP, BJ 4WD, R, б/у"),
                          ("Моторчик печки, BJ, CP, GF, EP, пластик, б/у, (ПИФ)", "Моторчик печки, BJ, CP, GF, EP, пластик, б/у"),
                          ("Диск тормозной, передний, KE, 17-, 297mm, проточен, б/у", "Диск тормозной, передний, KE, 17-, 297mm, проточен, б/у"),
                          ("Защитка моторного отсека, металлическая, BP,", "Защитка моторного отсека, металлическая, BP"),
                          ("А" * 110, "А" * 100)])
def test_avito_title(name: str, expected: str):
    title = avito_title(name)
    assert title == expected

# Тестирование приведения строки к формату OEM
@pytest.mark.parametrize("number, expected",
                         [("С100-66-350A", "C100-66-350A"),
                         ("FSE0-19-090, FSE1", "FSE0-19-090"),
                         ("B25F-50-221B (B25D)", "B25F-50-221B"),
                         ("E110-50-220 AA", "E110-50-220"),
                         ("1.422.094", "1-422-094"),
                         ("Номер стерт", None),
                         (None, None),
                         ("с100-66-350a", "C100-66-350A"),
                         ("В ассортименте", None),
                         ("B25H-28-380/390-", "B25H-28-380-390"),
                         ("B45A-52-410+420", "B45A-52-410"),
                         ("BBP3-66-CS0+BBM2-66-1S1", "BBP3-66-CS0")])
def test_clean_oem(number: str, expected: str):
    oem = clean_oem(number)
    assert oem == expected

# Тестирование определения OEM для позиции
@pytest.mark.parametrize("number, description, expected",
                         [("ZJ38-13-970C", "Капуста-дракон", "ZJ38-13-970C"),
                         ("Из РК", "Подходит, номер zj01-12-700", "ZJ01-12-700"),
                         ("Комплект болтов 9YA02", None, "9YA02"),
                         ("Номер стерт", None, None),
                         (None, None, None),
                         (None, "номер с100-66-350а", "C100-66-350A"),
                         ("Из набора", "без номера", None),
                         (None, "ZJ01-12-700 и B6S7-12-111", "ZJ01-12-700"),
                         ("Пробег 41580км", None, None),
                         ("под 2-х поддонную АКПП", None, None),
                         ("из РК 77A2411", None, "77A2411"),
                         ("B25H-28-380/390-чашка", None, "B25H-28-380-390")])
def test_avito_oem(number: str, description: str, expected: str):
    oem = avito_oem(number, description)
    assert oem == expected

# Тестирование нормализации бренда
@pytest.mark.parametrize("brand, expected",
                         [("SAT", "sat"),
                          ("G-brake", "gbrake"),
                          ("H+B Jakoparts", "hbjakoparts"),
                          ("Тосол-Синтез", "тосолсинтез"),
                          ("1-56 (Maruichi)", "156maruichi"),
                          (None, None)])
def test_normalize_brand(brand: str, expected: str):
    norm_brand = normalize_brand(brand)
    assert norm_brand == expected

# Тестирование загрузки справочника брендов Авито
def test_load_avito_brands(tmp_path):
    path = tmp_path / "brands.xml"
    xml_text = ('<?xml version="1.0" encoding="UTF-8"?>'
                   '<BrandValues>'
                   '<Brand>SAT</Brand>'
                   '<Brand>G-brake</Brand>'
                   '<Brand>Тосол-Синтез</Brand>'
                   '<Brand>A.M.C.</Brand>'
                   '<Brand>Amc</Brand>'
                   '</BrandValues>')
    path.write_text(xml_text, encoding="utf-8")
    brands = load_avito_brands(path)
    assert len(brands) == 4
    assert brands['sat'] == "SAT"
    assert brands['amc'] == "Amc"

# Фикстура для теста бренда
@pytest.fixture
def list_brands():
    return {"sat": "Sat", "gbrake": "GBRAKE"}

# Тестирование функции обработки производителя для прайс-листа
@pytest.mark.parametrize("producer, expected",
                         [(None, AVITO_DEFAULT_BRAND),
                          ("Контракт", AVITO_DEFAULT_BRAND),
                          ("KIA", "Hyundai-KIA"),
                          ("SAT", "Sat"),
                          ("G-brake", "GBRAKE"),
                          ("TP", AVITO_DEFAULT_BRAND),
                          ("AMC", "AMC Filter")])
def test_avito_brand(list_brands, producer: str, expected: str, ):
    brand = avito_brand(producer, list_brands)
    assert brand == expected


# Тестирование функции выбора категории позиции
@pytest.mark.parametrize("name, tab, expected",
                         [("Фара головная, BK", "5100", ("Автосвет", None, False)),
                          ("Прокладка ГБЦ, ZL", "1010", ("Двигатель", "Блок цилиндров, головка, картер", False)),
                          ("Стартер, ZJ", "1800", ("Двигатель", "Генераторы, стартеры", False)),
                          ("Свеча зажигания", "1800", ("Электрооборудование", None, False)),
                          ("Цапфа задняя, GH", "2600", ("Подвеска", None, False)),
                          ("Козырёк солнцезащитный, GH", None, ("Салон", None, False)),
                          ("Ноускат, GG", "9999", ("Трансмиссия и привод", "КПП в сборе", True)),
                          ("Ноускат, GG", None, ("Трансмиссия и привод", "КПП в сборе", True)),
                          ("Катушка зажигания, LF, L3, ER", "1810", ("Двигатель", "Катушка зажигания, свечи, электрика", False)),
                          ("Решётка дворников, GG, жабо, б/у", "5180", ("Кузов", "Молдинги, накладки, спойлеры", False)),
                          ("Разъём бензонасоса DW, б/у", "4200", ("Электрооборудование", None, False)),
                          ("Плафон освещения салона, BK, GG, б/у", "5125", ("Салон", None, False))])
def test_avito_category(name: str, tab: str | None, expected: tuple):
    assert avito_category(name, tab) == expected

# Тестирование функции приведения названия
@pytest.mark.parametrize("name, expected",
                        [("Фара головная, BK", "фара головная"),
                         ("Фара головная,", "фара головная"),
                         ("  Козырёк солнцезащитный, GH", "козырек солнцезащитный")])
def test_avito_name_key(name: str, expected: str):
    assert avito_name_key(name) == expected


# Тестирование словаря «ключ названия → tab»
def test_build_avito_tab_index():
    products = [
        factories.make_product({"id_in_1c": 1, "name": "Фара головная, BK", "tab": "5100"}),
        factories.make_product({"id_in_1c": 2, "name": "Фара головная, GH", "tab": "5101"}),
        factories.make_product({"id_in_1c": 3, "name": "Стартер, ZJ", "tab": "1800"}),
        factories.make_product({"id_in_1c": 4, "name": "Ноускат, GG", "tab": None}),
        factories.make_product({"id_in_1c": 5, "name": "Капот, GG", "tab": ""}),
    ]

    assert build_avito_tab_index(products) == {"фара головная": "5100", "стартер": "1800"}

# Тестирование описания объявления
@pytest.mark.parametrize("producer, description, expected_text",
                         [("Капремонт", "Описание из 1С", MAJOR_RENOVATION),
                          ("Mazda", "Описание из 1С", "Описание из 1С"),
                          ("Mazda", "   ", NO_DESCRIPTION_PHRASE),
                          (None, None, NO_DESCRIPTION_PHRASE)])
def test_avito_description(producer: str | None, description: str | None, expected_text: str):
    product = factories.make_product({"id_in_1c": 39430, "name": "Стартер, ZJ",
                                      "producer": producer, "description": description})

    expected = f"Стартер, ZJ\nНомер в программе: 39430\n\n{INITIAL_PHRASE}{expected_text}{END_PHRASE}"
    assert avito_description(product) == expected

# Тестирование полного объявления: теги, порядок, подтип, фото
def test_build_avito_offer():
    product = factories.make_product({"id_in_1c": 39430, "name": "Стартер, ZJ", "state": "Б/У",
                                      "producer": "SAT", "number": "ZJ38-18-400", "price": 5500})
    photos = ["https://test/photos/1/39430.jpg", "https://test/photos/2/39430.jpg"]

    ad, fixes = build_avito_offer(product, photos, {"sat": "Sat"}, "1800")

    tags = [child.tag for child in ad]
    assert tags == ["Id", "AdStatus", "ContactMethod", "ManagerName", "ContactPhone", "Address",
                    "Category", "GoodsType", "ProductType", "AdType", "SparePartType",
                    "EngineSparePartType", "Title", "Condition", "Price", "Images", "Availability",
                    "OEM", "Brand", "CountryExpedition", "Description"]
    assert ad.findtext("Id") == "39430"
    assert ad.findtext("SparePartType") == "Двигатель"
    assert ad.findtext("EngineSparePartType") == "Генераторы, стартеры"
    assert ad.findtext("Condition") == "Б/у"
    assert ad.findtext("Price") == "5500"
    assert ad.findtext("OEM") == "ZJ38-18-400"
    assert ad.findtext("Brand") == "Sat"
    assert [image.get("url") for image in ad.find("Images")] == photos
    assert fixes == []

# Тестирование объявления без подтипа, OEM и фото
def test_build_avito_offer_minimal():
    product = factories.make_product({"name": "Фара головная, BK", "number": None})

    ad, fixes = build_avito_offer(product, [], {}, "5100")

    assert ad.findtext("SparePartType") == "Автосвет"
    assert ad.find("EngineSparePartType") is None
    assert ad.find("TransmissionSparePartType") is None
    assert ad.find("BodySparePartType") is None
    assert ad.find("OEM") is None
    assert len(ad.find("Images")) == 0
    assert ad.findtext("Brand") == "MAZDA"
    assert fixes == [AvitoFix(100, "Фара головная, BK", None, FIX_NO_OEM_NEW, "")]

# Тестирование причин на исправление
@pytest.mark.parametrize("overrides, tab, expected_reasons",
                         [({"number": "Из РК", "description": "Номер ZJ38-18-400"}, "1800", [FIX_OEM_CLEANED]),
                          ({"name": "Ноускат, GG"}, None, [FIX_DEFAULT_CATEGORY]),
                          ({"producer": "TP"}, "1800", [FIX_BRAND_NOT_FOUND]),
                          ({"producer": "Контракт"}, "1800", []),
                          ({"number": None, "state": "Б/У"}, "1800", [FIX_NO_OEM_USED]),
                          ({"number": None, "state": "Новый"}, "1800", [FIX_NO_OEM_NEW]),
                          ({"producer": "KIA"}, "1800", []),
                          ({"name": "Суппорт тормозной передний правый, GE, GF, CP, BJ 4WD, R, под диск 300мм, с кронштейном, проверен, б/у"}, "3300", [FIX_TITLE_CUT]),
                          ({"name": "Суппорт тормозной передний правый, GE, GF, CP, BJ 4WD"}, "3300", [])])
def test_build_avito_offer_fixes(overrides: dict, tab: str | None, expected_reasons: list[str]):
    product = factories.make_product({"name": "Стартер, ZJ", "number": "ZJ38-18-400", **overrides})

    ad, fixes = build_avito_offer(product, [], {}, tab)

    assert [row.reason for row in fixes] == expected_reasons

# Тестирование сборки прайс-листа: фильтры и tab по названию
def test_build_avito_pricelist():
    products = [
        factories.make_product({"id_in_1c": 1, "name": "Фара головная, BK", "number": "B25D-51-030", "tab": "5100"}),
        factories.make_product({"id_in_1c": 2, "name": "Фара головная, GH", "number": "GS1D-51-030", "tab": None}),
        factories.make_product({"id_in_1c": 3, "name": "Услуга: замена масла", "tab": None}),
        factories.make_product({"id_in_1c": 4, "name": "Ступица передняя", "availability": "Под Заказ"}),
        factories.make_product({"id_in_1c": 5, "name": "Масло моторное, 5W30, 4л"}),
        factories.make_product({"id_in_1c": 6, "name": "Маслонасос, ZJ", "number": "ZJ01-14-100", "tab": "1400"}),
    ]
    photo_index = {1: ["https://test/photos/1/1.jpg"]}

    root, to_fix = build_avito_pricelist(products, photo_index, {})

    assert root.tag == "Ads"
    assert root.get("formatVersion") == "3"
    assert root.get("target") == "Avito.ru"
    assert [ad.findtext("Id") for ad in root] == ["1", "2", "6"]
    assert root[1].findtext("SparePartType") == "Автосвет"
    assert len(root[0].find("Images")) == 1
    assert to_fix == []

# Тестирование записи списка на исправление в Excel: новые без OEM — первыми
def test_write_avito_tofix(tmp_path):
    to_fix = [AvitoFix(1, "Ноускат, GG", None, FIX_NO_OEM_USED, ""),
              AvitoFix(1, "Ноускат, GG", None, FIX_DEFAULT_CATEGORY, "Трансмиссия и привод / КПП в сборе"),
              AvitoFix(2, "Фара головная, BK", None, FIX_NO_OEM_NEW, "")]
    path = tmp_path / "tofix.xlsx"

    write_avito_tofix(to_fix, path)

    rows = list(load_workbook(path).active.iter_rows(values_only=True))
    assert rows[0] == AVITO_TOFIX_HEADER
    assert rows[1] == (2, "Фара головная, BK", None, FIX_NO_OEM_NEW, None)
    assert rows[2] == (1, "Ноускат, GG", None, FIX_NO_OEM_USED, None)
    assert rows[3] == (1, "Ноускат, GG", None, FIX_DEFAULT_CATEGORY, "Трансмиссия и привод / КПП в сборе")
