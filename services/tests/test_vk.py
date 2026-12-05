from datetime import datetime

from services.tests import factories
from services.vk import build_vk_offer, build_vk_pricelist
from services.pricelist_texts import VK_NO_DESCRIPTION
from services.pricelists import ON_REQUEST
from services import vk
from services.vk import CONTRACT_VENDOR

# Тест создания позиции
def test_vk_offer():

    product = factories.make_product({
        "name": "Ступица Mazda 6",
        "producer": "Mazda",
        "number": "GJ6A-33-04X"
    })
    photos = ["https://test/photos/1/100.jpg", "https://test/photos/2/100.jpg"]

    offer = build_vk_offer(product, photos)

    assert offer.get("id") == "100"
    assert offer.findtext("name") == "Ступица Mazda 6"
    assert offer.findtext("vendor") == "Mazda"
    assert len(offer.findall("picture")) == 2
    assert offer.find("param[@name='Каталожный номер']").text == "GJ6A-33-04X"

# Тест создания позиции без производителя
def test_vk_offer_minimal():
    product = factories.make_product()
    photos = []

    offer = build_vk_offer(product, photos)

    assert offer.findtext("name") == "Ступица передняя"
    assert offer.findtext("vendor") is None
    assert offer.find("param[@name='Каталожный номер']") is None
    assert offer.find("param[@name='Состояние']").text == "Новый"
    assert offer.findtext("description") == VK_NO_DESCRIPTION

# Тест создания прайс-листа
def test_build_vk_pricelist():

    product_100 = factories.make_product()
    product_200 = factories.make_product({"id_in_1c": 200, "availability": ON_REQUEST})
    product_300 = factories.make_product({"id_in_1c": 300, "name": "Услуга шиномонтажа"})
    product_400 = factories.make_product({"id_in_1c": 400})
    photo_index = {
        100: ["https://test/photos/1/100.jpg"],
        200: ["https://test/photos/1/200.jpg"],
        300: ["https://test/photos/1/300.jpg"],
    }
    day = datetime(2026, 12, 1, 0, 30)

    root = build_vk_pricelist([product_100, product_200, product_300, product_400], photo_index, day)

    assert root.tag == "yml_catalog"
    assert root.get("date") == "2026-12-01 00:30"

    offers = root.find("shop/offers")

    assert len(offers) == 1
    assert offers[0].get("id") == "100"

# Тест лимита прайс-листа
def test_build_vk_pricelist_limit(monkeypatch, caplog):
    monkeypatch.setattr(vk, "VK_MAX_OFFERS", 2)

    product_100 = factories.make_product({"id_in_1c": 100})
    product_200 = factories.make_product({"id_in_1c": 200})
    product_300 = factories.make_product({"id_in_1c": 300})
    photo_index = {
        100: ["https://test/photos/1/100.jpg"],
        200: ["https://test/photos/1/200.jpg"],
        300: ["https://test/photos/1/300.jpg"],
    }
    day = datetime(2026, 12, 1, 0, 30)

    root = build_vk_pricelist([product_100, product_200, product_300], photo_index,day)

    offers = root.find("shop/offers")

    assert len(offers) == 2
    active_products = [o.get("id") for o in offers]
    assert active_products == ["100", "200"]
    assert "обрезан" in caplog.text

# Тест производителя контракт
def test_vk_offer_contract_vendor():
    product = factories.make_product({"producer": "Контракт"})

    offer = build_vk_offer(product, [])

    assert offer.findtext("vendor") == CONTRACT_VENDOR

# Тест короткого описания, добавляется название
def test_vk_offer_short_description():
    product = factories.make_product({"name": "Двигатель в сборе, B3-DW", "description": "B3-DW"})

    offer = build_vk_offer(product, [])

    assert offer.findtext("description") == "Двигатель в сборе, B3-DW B3-DW"

# Тест короткого описания, добавляется название
def test_vk_offer_normal_description():
    product = factories.make_product({"description": "1234567890"})

    offer = build_vk_offer(product, [])

    assert offer.findtext("description") == "1234567890"

# Тест короткого описания с пробелами по краям
def test_vk_offer_short_description_with_spaces():
    product = factories.make_product({"name": "Двигатель в сборе", "description": "   Седан   "})

    offer = build_vk_offer(product, [])

    assert offer.findtext("description") == "Двигатель в сборе Седан"
