import json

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
