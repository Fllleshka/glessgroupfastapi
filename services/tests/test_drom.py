import pytest
from decimal import Decimal
from datetime import datetime

from services.pricelists import ON_REQUEST
from services.pricelist_texts import SUPPLIER_INN, NO_DESCRIPTION_PHRASE
from services.drom import build_offer
from services.drom import build_drom_pricelists
from services.tests import factories


# Тестирование функции создания позиции в прайс-листе
def test_build_offer_in_stock():
    product = factories.make_product()
    url_photo = "https://test/photos/1/100.jpg"
    photos = [url_photo]
    offer = build_offer(product, photos)

    assert offer.findtext("Артикул") == "100"
    assert offer.findtext("Цена") == "1000"
    assert offer.findtext("Ссылка_на_фото") == url_photo
    assert offer.find("supplier") is None

# Тест позиции "под заказ"
def test_build_offer_on_request():
    product = factories.make_product({"availability": ON_REQUEST})
    offer = build_offer(product, [])

    assert offer.findtext("Цена") == "0"
    assert offer.findtext("supplier_art") == "100"
    assert offer.findtext("supplier_inn") == SUPPLIER_INN
    assert offer.findtext("Ссылка_на_фото") == ""

# Тест пустые поля и описание
def test_build_offer_empty_fields():
    product = factories.make_product()
    offer = build_offer(product, [])

    assert offer.findtext("Кузов") == ""
    assert NO_DESCRIPTION_PHRASE in offer.findtext("Описание")

# Тест формата количества
@pytest.mark.parametrize("amount, expected",[
                        (Decimal("10.00"), "10")])
def test_build_offer_amount(amount: Decimal, expected: str):
    product = factories.make_product({"amount": amount})
    offer = build_offer(product, [])

    assert offer.findtext("Количество") == expected

# Тестирование разделения
def test_build_drom_pricelists():
    product_normal = factories.make_product()
    product_on_request = factories.make_product({"id_in_1c": 200, "availability": ON_REQUEST})
    product_service = factories.make_product({"id_in_1c": 300, "name": "Услуга шиномонтажа"})
    photo_url = "https://test/photos/1/100.jpg"
    photo_index = {100: [photo_url]}
    generated_at = datetime(2026, 12, 1, 0, 30)

    in_stock, on_request = build_drom_pricelists([product_normal, product_on_request, product_service],
                                                 photo_index,
                                                 generated_at)

    assert len(in_stock) == 1
    assert len(on_request) == 1
    assert in_stock[0].findtext("Артикул") == "100"
    assert on_request[0].findtext("Артикул") == "200"
    assert in_stock[0].findtext("Ссылка_на_фото") == photo_url
    assert on_request.get("date") == "2026-12-01 00:30"
