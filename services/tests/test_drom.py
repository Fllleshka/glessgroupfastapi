import pytest

from database.models import Products
from decimal import Decimal
from datetime import datetime
import xml.etree.ElementTree as ET

from services.pricelist_texts import SUPPLIER_INN, NO_DESCRIPTION_PHRASE
from services.drom import ON_REQUEST
from services.drom import build_photo_index
from services.drom import build_offer
from services.drom import build_drom_pricelists
from services.drom import add_field
from services.drom import write_xml


TEST_BASE_URL = "https://test/photos/"

# Тестирование для одной папки
def test_photo_index_single(tmp_path):
    (tmp_path / "1").mkdir()
    (tmp_path / "1" / "100.jpg").touch()
    result = build_photo_index(tmp_path, TEST_BASE_URL)
    assert result == {100: ["https://test/photos/1/100.jpg"]}

# Тестирование двух папок
def test_photo_index_two_folders(tmp_path):
    (tmp_path / "1").mkdir()
    (tmp_path / "1" / "100.jpg").touch()
    (tmp_path / "2").mkdir()
    (tmp_path / "2" / "100.jpg").touch()
    result = build_photo_index(tmp_path, TEST_BASE_URL)
    assert result == {100: ["https://test/photos/1/100.jpg",
                            "https://test/photos/2/100.jpg"]}

# Тестирование ненужных файлов
@pytest.mark.parametrize("filename",
                         ["Thumbs.db", "100.png", "abc.jpg", "100 (копия).jpg"])
def test_photo_index_skips_junk(tmp_path, filename):
    (tmp_path / "1").mkdir()
    (tmp_path / "1" / filename).touch()
    result = build_photo_index(tmp_path, TEST_BASE_URL)
    assert result == {}

# Тестирование на заглавные буквы
def test_photo_index_uppercase_jpg(tmp_path):
    (tmp_path / "1").mkdir()
    (tmp_path / "1" / "200.JPG").touch()
    result = build_photo_index(tmp_path, TEST_BASE_URL)
    assert result == {200: ["https://test/photos/1/200.JPG"]}

# Тестирование файла в корне
def test_photo_index_ignores_root_files(tmp_path):
    (tmp_path / "1").mkdir()
    (tmp_path / "300.jpg").touch()
    result = build_photo_index(tmp_path, TEST_BASE_URL)
    assert result == {}

# Тестирование пустой папки
def test_photo_index_empty(tmp_path):
    result = build_photo_index(tmp_path, TEST_BASE_URL)
    assert result == {}

# Создание продукта для тестирования
def make_product(overrides: dict | None = None) -> Products:
    attributes = {
        "id_in_1c": 100,
        "name": "Ступица передняя",
        "state": "Новый",
        "amount": Decimal("1.00"),
        "price": 1000,
        "availability": "В наличии",
    }

    return Products(**{**attributes, **(overrides or {})})

# Тестирование функции создания позиции в прайс-листе
def test_build_offer_in_stock():
    product = make_product()
    url_photo = "https://test/photos/1/100.jpg"
    photos = [url_photo]
    offer = build_offer(product, photos)

    assert offer.findtext("Артикул") == "100"
    assert offer.findtext("Цена") == "1000"
    assert offer.findtext("Ссылка_на_фото") == url_photo
    assert offer.find("supplier") is None

# Тест позиции "под заказ"
def test_build_offer_on_request():
    product = make_product({"availability": ON_REQUEST})
    offer = build_offer(product, [])

    assert offer.findtext("Цена") == "0"
    assert offer.findtext("supplier_art") == "100"
    assert offer.findtext("supplier_inn") == SUPPLIER_INN
    assert offer.findtext("Ссылка_на_фото") == ""

# Тест пустые поля и описание
def test_build_offer_empty_fields():
    product = make_product()
    offer = build_offer(product, [])

    assert offer.findtext("Кузов") == ""
    assert NO_DESCRIPTION_PHRASE in offer.findtext("Описание")

# Тест формата количества
@pytest.mark.parametrize("amount, expected",[
                        (Decimal("1.00"), "1"),
                        (Decimal("2.50"), "2.5"),
                        (Decimal("10.00"), "10"),
                        (Decimal("0.75"), "0.75")])
def test_build_offer_amount(amount: Decimal, expected: str):
    product = make_product({"amount": amount})
    offer = build_offer(product, [])

    assert offer.findtext("Количество") == expected

# Тестирование разделения
def test_build_drom_pricelists():
    product_normal = make_product()
    product_on_request = make_product({"id_in_1c": 200, "availability": ON_REQUEST})
    product_service = make_product({"id_in_1c": 300, "name": "Услуга шиномонтажа"})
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

# Тестирование записи в xml файл
def test_write_xml(tmp_path):
    root = ET.Element("offers")
    add_field(root, "Артикул", 100)
    path = tmp_path / "test.xml"

    write_xml(root, path)

    assert path.exists() is True
    assert path.with_suffix(".tmp").exists() is False
    content = path.read_text(encoding='utf-8')
    assert content.startswith("<?xml version='1.0' encoding='UTF-8'?>") is True
    assert "<Артикул>100</Артикул>" in content