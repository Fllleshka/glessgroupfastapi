from datetime import datetime

from services.tests import factories
from services.doublegis import build_2gis_offer
from services.pricelist_texts import INITIAL_PHRASE, END_PHRASE, NO_DESCRIPTION_PHRASE
from services.doublegis import CONTRACT_VENDOR, CONTRACT_PRODUCER
from services.pricelists import ON_REQUEST, SERVICE
from services.doublegis import build_2gis_pricelist

# Тест создания позиции
def test_2gis_offer():

    product = factories.make_product({
        "id_in_1c": 100,
        "name": "Ступица Mazda 6",
        "producer": "Mazda",
        "number": "GJ6A-33-04X",
        "price": 10000,
        "description": "Контрактная деталь"
    })
    photos = ["https://test/photos/1/100.jpg", "https://test/photos/2/100.jpg"]

    offer = build_2gis_offer(product, photos)

    assert offer.get("id") == "100"
    assert offer.findtext("name") == "Ступица Mazda 6"
    assert offer.findtext("vendor") == "Mazda"
    assert offer.findtext("price") == "10000"
    assert len(offer.findall("picture")) == 2
    assert offer.findtext("currencyId") == "RUB"
    assert offer.findtext("categoryId") == "1"
    assert offer.findtext("description") == f"GJ6A-33-04X\n{INITIAL_PHRASE}Контрактная деталь{END_PHRASE}"
    assert offer.get("available") == "true"

# Тест минимальной позиции
def test_2gis_offer_minimal():
    product = factories.make_product()
    photos = []

    offer = build_2gis_offer(product, photos)

    assert offer.find("vendor") is None
    assert offer.find("picture") is None
    assert offer.findtext("description") == f"{INITIAL_PHRASE}{NO_DESCRIPTION_PHRASE}{END_PHRASE}"

# Тест замены контракт на Mazda
def test_2gis_offer_contract_vendor():
    product = factories.make_product({"producer": CONTRACT_PRODUCER})
    photos = []

    offer = build_2gis_offer(product, photos)

    assert offer.findtext("vendor") == CONTRACT_VENDOR

# Тест с наличием описания и отсутствием номера
def test_2gis_offer_description_without_number():
    product = factories.make_product({"description": "Контрактная деталь"})
    photos = []

    offer = build_2gis_offer(product, photos)

    assert offer.findtext("description") == f"{INITIAL_PHRASE}Контрактная деталь{END_PHRASE}"

# Тест с наличием номера и отсутствием описания
def test_2gis_offer_number_without_description():
    number = "GJ6A-33-04X"
    product = factories.make_product({"number": number})
    photos = []

    offer = build_2gis_offer(product, photos)

    assert offer.findtext("description") == f"{number}\n{INITIAL_PHRASE}{NO_DESCRIPTION_PHRASE}{END_PHRASE}"


# Тест создания прайс-листа
def test_build_2gis_pricelist():

    product_100 = factories.make_product({"id_in_1c": 100})
    product_200 = factories.make_product({"id_in_1c": 200, "availability": ON_REQUEST})
    product_300 = factories.make_product({"id_in_1c": 300, "name": f"{SERVICE} шиномонтажа"})
    product_400 = factories.make_product({"id_in_1c": 400})
    photo_index = {
        100: ["https://test/photos/1/100.jpg"],
        200: ["https://test/photos/1/200.jpg"],
        300: ["https://test/photos/1/300.jpg"],
    }
    day = datetime(2026, 12, 1, 0, 30)

    root = build_2gis_pricelist ([product_100, product_200, product_300, product_400], photo_index, day)

    assert root.tag == "yml_catalog"
    assert root.get("date") == "2026-12-01 00:30"

    offers = root.find("shop/offers")

    assert len(offers) == 2
    assert [offer.get("id") for offer in offers] == ["100", "400"]
    assert offers[1].find("picture") is None
    assert root.find("shop/categories/category").get("id") == "1"