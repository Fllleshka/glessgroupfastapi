import pytest
import xml.etree.ElementTree as ET
from decimal import Decimal
from datetime import date

from services.pricelists import build_photo_index
from services.pricelists import add_field
from services.pricelists import write_xml
from services.pricelists import format_amount
from services.pricelists import load_active_products
from services.pricelists import build_epc_index, with_epc, epc_for_all, epc_for_marketplaces, ON_REQUEST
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


# ---------- Схемы из каталога Mazda EPC ----------

def make_epc_pair(folder, id_in_1c):
    (folder / "epc").mkdir(exist_ok=True)
    (folder / "epc" / f"{id_in_1c}_1.jpg").touch()
    (folder / "epc" / f"{id_in_1c}_2.jpg").touch()


def test_epc_index(tmp_path):
    make_epc_pair(tmp_path, 100)
    (tmp_path / "epc" / "200_1.jpg").touch()
    (tmp_path / "epc" / "abc_1.jpg").touch()
    (tmp_path / "epc" / "abc_2.jpg").touch()
    (tmp_path / "epc" / "manifest.json").touch()

    assert build_epc_index(tmp_path, TEST_BASE_URL) == {
        100: ["https://test/photos/epc/100_1.jpg", "https://test/photos/epc/100_2.jpg"]}


def test_epc_index_no_folder(tmp_path):
    assert build_epc_index(tmp_path, TEST_BASE_URL) == {}


def test_with_epc():
    epc_index = {1: ["e1_1", "e1_2"], 2: ["e2_1", "e2_2"], 3: ["e3_1", "e3_2"], 4: ["e4_1", "e4_2"]}
    photo_index = {1: ["own1"], 2: []}
    products = [factories.make_product({"id_in_1c": number}) for number in (1, 2, 3, 5)]

    result = with_epc(photo_index, epc_index, products, epc_for_all)

    # 1 — своё фото важнее, 2 — пустой список = нет фото, 3 — схема, 4 нет среди позиций, 5 — нет схемы
    assert result == {1: ["own1"], 2: ["e2_1", "e2_2"], 3: ["e3_1", "e3_2"]}
    assert photo_index == {1: ["own1"], 2: []}
    assert epc_index[2] == ["e2_1", "e2_2"]


def test_with_epc_not_allowed():
    products = [factories.make_product({"id_in_1c": 1})]

    assert with_epc({}, {1: ["e1_1", "e1_2"]}, products, lambda product: False) == {}


@pytest.mark.parametrize("overrides, expected", [
    ({"state": "Новый", "availability": "В наличии"}, True),
    ({"state": "Б/У", "availability": "В наличии"}, False),
    ({"state": "Новый", "availability": ON_REQUEST}, False),
])
def test_epc_for_marketplaces(overrides, expected):
    assert epc_for_marketplaces(factories.make_product(overrides)) is expected
