import json

import pytest

from services.avito import AVITO_OILS_SPECS_FILE
from services.avito import OilSpec
from services.avito import normalize_oil_number
from services.avito import load_oil_specs
from services.avito import find_oil_spec
from services.avito import AVITO_ATF_FILE
from services.avito import load_atf_rules
from services.avito import find_atf
from services.avito import load_avito_values
from services.avito import AVITO_ASTM_FILE
from services.avito import load_astm_rules
from services.avito import find_astm
from services.avito import AVITO_API_FILE
from services.avito import AVITO_ACEA_FILE
from services.avito import AVITO_SAE_MOTOR_FILE
from services.tests import factories
from services.avito import load_avito_oils, load_avito_brands, AVITO_BRANDS_FILE
from services.avito import avito_oil_kind, avito_oil_excluded, avito_skip
from services.avito import oil_volume_liters, avito_volume, oil_sae, oil_spec_values, oil_gl, oil_dot, coolant_color
from services.avito import build_avito_oil_offer, build_avito_pricelist
from services.avito import OIL_MOTOR, OIL_TRANSMISSION, OIL_BRAKE, OIL_COOLANT, OIL_WASHER, OIL_CHEMISTRY
from services.avito import FIX_OIL_NO_COLOR, FIX_OIL_NO_SPEC, FIX_OIL_NO_VOLUME


def test_normalize_oil_number():
    assert normalize_oil_number("ZEPRO Euro spec 5W-40  SN/CF") == "ZEPRO EURO SPEC 5W40 SN/CF"
    assert normalize_oil_number(None) == ""


def test_load_oil_specs_real_file():
    specs = load_oil_specs(AVITO_OILS_SPECS_FILE)
    assert specs["ZEPRO TOURING 5W30"] == OilSpec("Idemitsu Zepro Touring 5W-30", ["SN"], [])
    assert specs["ZEPRO DIESEL DL1 5W30"] == OilSpec("Idemitsu Zepro Diesel DL-1 5W-30", [], ["C2"])
    for spec in specs.values():
        assert spec.api or spec.acea


def test_find_oil_spec_real_numbers():
    specs = load_oil_specs(AVITO_OILS_SPECS_FILE)
    assert find_oil_spec("ZEPRO Touring 5W30", specs).api == ["SN"]
    assert find_oil_spec("ZEPRO TOURING 5W30 42510010", specs).api == ["SN"]
    assert find_oil_spec("ZEPRO TOURING 5W30 42510040", specs).api == ["SN"]
    assert find_oil_spec("ZEPRO EURO SPEC 5W40 18490010", specs) == OilSpec("Idemitsu Zepro Euro Spec 5W-40", ["SN/CF"], ["A3/B4"])
    assert find_oil_spec("ZEPRO Euro spec 5W40 SN/CF F-S", specs).acea == ["A3/B4"]
    assert find_oil_spec("ZEPRO DIESEL DL1 5W30 21560040", specs).acea == ["C2"]
    assert find_oil_spec("3708 Top Tec 4200 5W-30", specs) == OilSpec("Liqui Moly Top Tec 4200 5W-30", ["SP"], ["C3"])


def test_find_oil_spec_not_found():
    specs = load_oil_specs(AVITO_OILS_SPECS_FILE)
    assert find_oil_spec("ECO MEDALIST 0W20 SN/GF-5", specs) is None
    assert find_oil_spec("ZEPRO TOURING 0W20", specs) is None
    assert find_oil_spec(None, specs) is None


def test_find_oil_spec_longest_key(tmp_path):
    path = tmp_path / "specs.json"
    path.write_text(json.dumps({"by_number": {
        "ZEPRO TOURING": {"name": "Короткий", "api": ["SN"], "acea": []},
        "ZEPRO TOURING PRO": {"name": "Длинный", "api": ["SN/CF"], "acea": []},
    }, "atf_by_name": {}}), encoding="utf-8")
    specs = load_oil_specs(path)
    assert find_oil_spec("ZEPRO TOURING PRO 0W30", specs).name == "Длинный"
    assert find_oil_spec("ZEPRO TOURING 5W30", specs).name == "Короткий"



def test_atf_rules_values_in_avito_dictionary():
    allowed = load_avito_values(AVITO_ATF_FILE, "ATF")
    assert len(allowed) == 63
    rules = load_atf_rules(AVITO_OILS_SPECS_FILE)
    for values in rules.values():
        for value in values:
            assert value in allowed


def test_find_atf_real_names():
    rules = load_atf_rules(AVITO_OILS_SPECS_FILE)
    assert find_atf("Масло для АКПП, 1л, SKYACTIV", rules) == ["ATF FZ"]
    assert find_atf("Масло для АКПП, 4л, ATF-FZ, SKYACTIV", rules) == ["ATF FZ"]
    assert find_atf("Масло для АКПП, 1л, (TOYOTA ATF T-IV), пластик, для CX-7", rules) == ["Type T-IV"]
    assert find_atf("Масло для АКПП, (M3/M5/F1), 200л, литрами на розлив, (ПИФ)", rules) == ["ATF M-III", "ATF M-V", "ATF F-1"]
    assert find_atf("Масло трансмиссионное, гипоидное, 1л, GL-5, для заднего редуктора, раздатки", rules) == []
    assert find_atf(None, rules) == []


def test_astm_rules_values_in_avito_dictionary():
    allowed = load_avito_values(AVITO_ASTM_FILE, "ASTM")
    assert len(allowed) == 32
    rules = load_astm_rules(AVITO_OILS_SPECS_FILE)
    for values in rules.values():
        for value in values:
            assert value in allowed


def test_find_astm_real_numbers():
    rules = load_astm_rules(AVITO_OILS_SPECS_FILE)
    assert find_astm("FELIX Prolonger, G11", rules) == ["D3306", "D4985"]
    assert find_astm("FELIX PROLONGER", rules) == ["D3306", "D4985"]
    assert find_astm("FELIX Carbox", rules) == ["D3306", "D4985", "D6210"]
    assert find_astm("FELIX Carbox SQ", rules) == ["D3306", "D4985"]
    assert find_astm("LL2GP60", rules) == ["D3306"]
    assert find_astm("LL2RP60", rules) == ["D3306"]
    assert find_astm("C122CL005A4X", rules) == ["D3306"]
    assert find_astm("РосДот - 4", rules) == []
    assert find_astm(None, rules) == []


def test_oil_specs_api_values_in_avito_dictionary():
    allowed = load_avito_values(AVITO_API_FILE, "API")
    assert len(allowed) == 53
    for spec in load_oil_specs(AVITO_OILS_SPECS_FILE).values():
        for value in spec.api:
            assert value in allowed


def test_avito_sae_motor_dictionary():
    allowed = load_avito_values(AVITO_SAE_MOTOR_FILE, "SAE")
    assert len(allowed) == 42
    assert {"0W-20", "5W-30", "5W-40"} <= allowed


def test_oil_specs_acea_values_in_avito_dictionary():
    allowed = load_avito_values(AVITO_ACEA_FILE, "ACEA")
    assert len(allowed) == 33
    for spec in load_oil_specs(AVITO_OILS_SPECS_FILE).values():
        for value in spec.acea:
            assert value in allowed



OILS = load_avito_oils()
BRANDS = load_avito_brands(AVITO_BRANDS_FILE)


@pytest.mark.parametrize("name, kind", [
    ("Масло моторное, 4л+1л", OIL_MOTOR),
    ("Масло для АКПП, 1л, SKYACTIV", OIL_TRANSMISSION),
    ("Масло трансмиссионное, гипоидное, 1л, GL4 для МКПП", OIL_TRANSMISSION),
    ("Жидкость тормозная, 0,910 л., (ПИФ)", OIL_BRAKE),
    ("Антифриз, 2л. зелёный, -52", OIL_COOLANT),
    ("Жидкость незамерзайка, 5л. зелёная", OIL_WASHER),
    ("Смазка ЛИТОЛ", OIL_CHEMISTRY),
    ("Очиститель карбюратора, 650 мл", OIL_CHEMISTRY),
    ("Промывка двигателя 3 мин. 443 мл., (ПИФ)", OIL_CHEMISTRY),
    ("Маслонасос, ZJ", None),
    ("Масло компрессорное, 1л", None),
])
def test_avito_oil_kind(name, kind):
    assert avito_oil_kind(name) == kind


def test_avito_oil_excluded():
    assert avito_oil_excluded("Масло компрессорное, 1л")
    assert avito_oil_excluded("Жидкость для тестирования форсунок 1л., (ПИФ)")
    assert avito_oil_excluded("Масло для АКПП, (M3/M5/F1), 200л, бочка")
    assert avito_oil_excluded("Антифриз, 230кг, бочка, красный, G12, (ПИФ)")
    assert not avito_oil_excluded("Антифриз, 230кг, бочка, зелёный, G11, литрами на розлив, (ПИФ)")
    assert not avito_oil_excluded("Масло моторное, 4л")


@pytest.mark.parametrize("name, liters", [
    ("Масло моторное, 4л+1л", 5.0),
    ("Масло моторное, 4л, ж/б, литрами на розлив", 1.0),
    ("Жидкость тормозная, 0,910 л., (ПИФ)", 0.91),
    ("Жидкость тормозная, 0.455 л., (ПИФ)", 0.455),
    ("Масло моторное, 1л.830077226", 1.0),
    ("Антифриз, 1кг. канистра, зелёный, G11", 1.0),
    ("Антифриз, 5кг. зелёный", 5.0),
    ("Смазка ЛИТОЛ", None),
])
def test_oil_volume_liters(name, liters):
    result = oil_volume_liters(name)
    if liters is None:
        assert result is None
    else:
        assert result == pytest.approx(liters)


def test_avito_volume_nearest():
    volumes = OILS.templates[OIL_BRAKE]["volumes"]
    assert avito_volume(0.455, volumes) == "0,5 л"
    assert avito_volume(0.91, volumes) == "1 л"
    assert avito_volume(5.0, OILS.templates[OIL_COOLANT]["volumes"]) == "5 л"


def test_oil_sae_and_specs():
    assert oil_sae("EXTREME 5W30 SN/GF-5 F-S", OILS.sae_motor) == "5W-30"
    assert oil_sae("MAZDA FS SN/GF-5 0W-20", OILS.sae_motor) == "0W-20"
    assert oil_sae("Geartec, 80W90", set(OILS.templates[OIL_TRANSMISSION]["sae"])) == "80W-90"
    assert oil_sae("830077226", OILS.sae_motor) is None
    assert oil_spec_values("EXTREME 5W30 SN/GF-5 F-S", OILS.api) == ["SN", "GF-5"]
    assert oil_spec_values("EXTREME 5W40 SN/CF F-S", OILS.api) == ["SN/CF"]
    assert oil_spec_values("5W30, SP/CF, GF-6A", OILS.api) == ["SP", "CF"]
    assert oil_gl("гипоидное, 1л, GL4 для МКПП", OILS.api) == ["GL-4"]
    assert oil_gl("GL-5, для заднего редуктора", OILS.api) == ["GL-5"]
    assert oil_dot("РосДот - 4") == "DOT 4"
    assert oil_dot("DOT 5.1") == "DOT 5.1"
    assert coolant_color("Антифриз, 2л. зелёный, -52") == "зеленый"
    assert coolant_color("Жидкость, сине-зелёная") == "сине-зеленый"
    assert coolant_color("Антифриз, 1л, FL22, тетрапак, б/у") is None


def _fields(ad):
    return {child.tag: (child.text if len(child) == 0 else [option.text for option in child]) for child in ad}


def test_build_avito_oil_offer_motor():
    product = factories.make_product({"id_in_1c": 42582, "name": "Масло моторное, 1л., (ПИФ) Н",
                                      "producer": "ZEPRO", "number": "ZEPRO EURO SPEC 5W40 18490010", "price": 1800})
    ad, fixes = build_avito_oil_offer(product, [], BRANDS, OIL_MOTOR, OILS)
    fields = _fields(ad)
    assert fields["GoodsType"] == "Масла и автохимия"
    assert fields["ProductType"] == OIL_MOTOR
    assert fields["Brand"] == "Zepro"
    assert fields["SAE"] == "5W-40"
    assert fields["Volume"] == "1 л"
    assert fields["ACEA"] == ["A3/B4"]
    assert fields["API"] == ["SN/CF"]
    assert "SparePartType" not in fields and "OEM" not in fields
    assert fixes == []


def test_build_avito_oil_offer_brake_and_coolant():
    brake = factories.make_product({"name": "Жидкость тормозная, 0,910 л., (ПИФ)", "producer": None, "number": "РосДот - 4"})
    fields = _fields(build_avito_oil_offer(brake, [], BRANDS, OIL_BRAKE, OILS)[0])
    assert (fields["Brand"], fields["Volume"], fields["DOT"]) == ("Rosdot", "1 л", "DOT 4")

    coolant = factories.make_product({"name": "Антифриз, 3кг. зелёный", "producer": "Тосол-Синтез", "number": "FELIX Prolonger G11"})
    fields = _fields(build_avito_oil_offer(coolant, [], BRANDS, OIL_COOLANT, OILS)[0])
    assert (fields["Brand"], fields["Color"], fields["Volume"]) == ("Felix", "зеленый", "3 л")
    assert fields["ASTM"] == ["D3306", "D4985"]


def test_build_avito_oil_offer_transmission_atf():
    product = factories.make_product({"name": "Масло для АКПП, 4л, ATF-FZ, SKYACTIV", "producer": "RAVENOL", "number": "1211130004"})
    fields = _fields(build_avito_oil_offer(product, [], BRANDS, OIL_TRANSMISSION, OILS)[0])
    assert fields["SAE"] == "Не подлежит классификации по SAE"
    assert fields["ATF"] == ["ATF FZ"]
    assert "API" not in fields


@pytest.mark.parametrize("overrides, kind, reason", [
    ({"name": "Антифриз, 1л, FL22, тетрапак, б/у", "number": "C122CL005A4X"}, OIL_COOLANT, FIX_OIL_NO_COLOR),
    ({"name": "Масло моторное, 1л", "number": "ECO 0W20"}, OIL_MOTOR, FIX_OIL_NO_SPEC),
    ({"name": "Масло моторное", "number": "5W30 SN"}, OIL_MOTOR, FIX_OIL_NO_VOLUME),
])
def test_build_avito_oil_offer_not_exported(overrides, kind, reason):
    product = factories.make_product(overrides)
    ad, fixes = build_avito_oil_offer(product, [], BRANDS, kind, OILS)
    assert ad is None
    assert [row.reason for row in fixes] == [reason]


def test_build_avito_pricelist_with_oils():
    products = [
        factories.make_product({"id_in_1c": 1, "name": "Фара головная, BK", "number": "B25D-51-030", "tab": "5100"}),
        factories.make_product({"id_in_1c": 2, "name": "Масло моторное, 4л+1л", "producer": "IDEMITSU", "number": "EXTREME 5W30 SN/GF-5 F-S"}),
        factories.make_product({"id_in_1c": 3, "name": "Масло компрессорное, 1л", "number": "VG-100"}),
        factories.make_product({"id_in_1c": 4, "name": "Антифриз, 230кг, бочка, красный, G12, (ПИФ)"}),
        factories.make_product({"id_in_1c": 5, "name": "Смазка ЛИТОЛ", "number": "300 гр."}),
        factories.make_product({"id_in_1c": 6, "name": "Антифриз, 1л, FL22, тетрапак, б/у", "number": "C122CL005A4X"}),
    ]
    root, to_fix = build_avito_pricelist(products, {}, BRANDS, OILS)
    assert [ad.findtext("Id") for ad in root] == ["1", "2", "5"]
    assert root[1].findtext("Volume") == "5 л"
    assert root[2].findtext("ProductType") == OIL_CHEMISTRY
    assert [row.id_in_1c for row in to_fix] == [6]
    # Без справочников масел (как раньше) масла не выгружаются, смазки — да
    assert avito_skip(products[1], False)
    assert not avito_skip(products[4], False)


def test_avito_skip_excluded_id():
    product = factories.make_product({"id_in_1c": 27305, "name": "Масло моторное, 20л, для турбин",
                                      "producer": "LIQUI MOLY", "number": "3708 Top Tec 4200 5W-30"})
    assert avito_skip(product, True)
    assert avito_skip(product, False)
