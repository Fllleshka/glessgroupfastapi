import pytest
import xml.etree.ElementTree as ET
from decimal import Decimal
from datetime import date

from services.pricelists import build_photo_index
from services.pricelists import add_field
from services.pricelists import write_xml
from services.pricelists import format_amount
from services.pricelists import load_active_products
from services.tests import factories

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

# Тестирование приведения к нормальному виду количества
@pytest.mark.parametrize("amount, expected",[
                        (Decimal("1.00"), "1"),
                        (Decimal("2.50"), "2.5"),
                        (Decimal("10.00"), "10"),
                        (Decimal("0.75"), "0.75")])
def test_format_amount(amount, expected):
    assert format_amount(amount) == expected

# Тест вывода необходимых записей из таблицы
def test_load_active_products(products_session):
    day = date(2026, 12, 1)
    product_300 = factories.make_product({"id_in_1c": 300, "last_seen_at": day})
    product_100 = factories.make_product({"id_in_1c": 100, "last_seen_at": day})
    product_200 = factories.make_product({"id_in_1c": 200, "last_seen_at": day, "lost": True})

    products_session.add_all([product_300, product_100, product_200])
    products_session.commit()

    result = load_active_products(products_session)

    ids = [p.id_in_1c for p in result]

    assert ids == [100, 300]
