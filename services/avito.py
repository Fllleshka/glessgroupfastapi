import json
import logging
import os
import re
from pathlib import Path
from typing import NamedTuple
import xml.etree.ElementTree as ET

from openpyxl import Workbook
from sqlalchemy.orm import Session

from config import get_settings
from database.models import Products
from services.pricelist_texts import INITIAL_PHRASE, END_PHRASE, NO_DESCRIPTION_PHRASE
from services.pricelist_texts import MAJOR_RENOVATION, MADE_IN_CHINA, MADE_IN_RUSSIA, MADE_IN_GLESS
from services.pricelists import add_field, build_photo_index, write_xml, load_active_products
from services.pricelists import SERVICE, ON_REQUEST
from services.pricelists import build_epc_index, with_epc, epc_for_marketplaces

# Файлы
AVITO_FILE = "avitooutputinstock.xml"
AVITO_TOFIX_FILE = "avitooutputinstock_tofix.xlsx"
AVITO_BRANDS_FILE = Path(__file__).resolve().parent / "data" / "avito_brands.xml"
AVITO_OILS_SPECS_FILE = Path(__file__).resolve().parent / "data" / "avito_oils_specs.json"
AVITO_ATF_FILE = Path(__file__).resolve().parent / "data" / "avito_atf.xml"
AVITO_ASTM_FILE = Path(__file__).resolve().parent / "data" / "avito_astm.xml"
AVITO_API_FILE = Path(__file__).resolve().parent / "data" / "avito_api.xml"
AVITO_ACEA_FILE = Path(__file__).resolve().parent / "data" / "avito_acea.xml"
AVITO_SAE_MOTOR_FILE = Path(__file__).resolve().parent / "data" / "avito_sae_motor.xml"
AVITO_OILS_TEMPLATES_FILE = Path(__file__).resolve().parent / "data" / "avito_oils_templates.json"

# Постоянные поля объявления (как в рабочем прайсе)
AVITO_AD_STATUS = "Free"
AVITO_CONTACT_METHOD = "По телефону и в сообщениях"
AVITO_MANAGER_NAME = "Владислав"
AVITO_CONTACT_PHONE = "+79059402069"
AVITO_ADDRESS = "Россия, Омская область, Омск, улица Лизы Чайкина, 7к3"
AVITO_CATEGORY = "Запчасти и аксессуары"
AVITO_GOODS_TYPE = "Запчасти"
AVITO_PRODUCT_TYPE = "Для автомобилей"
AVITO_AD_TYPE = "Товар приобретен на продажу"
AVITO_AVAILABILITY = "В наличии"
AVITO_COUNTRY = "Россия"
AVITO_DESCRIPTION_MAX = 7500

# Тег подтипа для категорий, где он обязателен
AVITO_SUBTYPE_TAGS = {
    "Двигатель": "EngineSparePartType",
    "Трансмиссия и привод": "TransmissionSparePartType",
    "Кузов": "BodySparePartType",
}

# Фразы, которые заменяют описание из 1С по производителю
AVITO_PRODUCER_PHRASES = {
    "Капремонт": MAJOR_RENOVATION,
    "Переборка": MAJOR_RENOVATION,
    "Китай": MADE_IN_CHINA,
    "Тайвань": MADE_IN_CHINA,
    "Россия": MADE_IN_RUSSIA,
    "Прокачана": MADE_IN_GLESS,
}

# Масла и жидкости (по точному началу названия). Без справочников масел (oils=None) не выгружаются
AVITO_OIL_PREFIXES = ("Масло моторное", "Масло для АКПП", "Масло трансмиссионное",
                      "Масло компрессорное", "Антифриз", "Жидкость", "Незамерзайка")

# Масла и автохимия: GoodsType и типы товара (ProductType)
AVITO_OILS_GOODS_TYPE = "Масла и автохимия"
OIL_MOTOR = "Моторные масла"
OIL_TRANSMISSION = "Трансмиссионные масла"
OIL_BRAKE = "Тормозные жидкости"
OIL_COOLANT = "Охлаждающие жидкости"
OIL_WASHER = "Жидкости для омывателя стекла"
OIL_CHEMISTRY = "Промывочные жидкости, присадки и смазки"
# Тип товара по началу названия (порядок важен: точнее — раньше)
AVITO_OIL_KINDS = (
    ("Масло моторное", OIL_MOTOR),
    ("Масло для АКПП", OIL_TRANSMISSION),
    ("Масло трансмиссионное", OIL_TRANSMISSION),
    ("Жидкость тормозная", OIL_BRAKE),
    ("Антифриз", OIL_COOLANT),
    ("Жидкость незамерзайка", OIL_WASHER),
    ("Незамерзайка", OIL_WASHER),
    ("Смазка", OIL_CHEMISTRY),
    ("Очиститель", OIL_CHEMISTRY),
    ("Промывка", OIL_CHEMISTRY),
)
# Не выгружаем вообще (решение 11)
AVITO_OIL_EXCLUDED = ("Масло компрессорное", "Жидкость для тестирования форсунок")
# Отдельные позиции, которые не выгружаем (id в 1С): 27305 — Liqui Moly 20 л, продаётся за литр (17.12)
AVITO_EXCLUDED_IDS = {27305}
OIL_DRAFT = "на розлив"
OIL_BARREL = "бочка"
OIL_DRAFT_VOLUME = 1.0
SAE_NOT_CLASSIFIED = "Не подлежит классификации по SAE"
AVITO_DOT_VALUES = ("DOT 3", "DOT 4", "DOT 4+", "DOT 5", "DOT 5.1", "DOT 6")
# Цвет охлаждающей жидкости: основа слова в названии -> значение Авито (сине-зелёный — раньше синего и зелёного)
AVITO_COOLANT_COLORS = (("сине-зелен", "сине-зеленый"), ("бесцвет", "бесцветный"), ("желт", "желтый"),
                        ("зелен", "зеленый"), ("красн", "красный"), ("оранж", "оранжевый"),
                        ("розов", "розовый"), ("син", "синий"), ("фиолет", "фиолетовый"))
# Бренд по фрагменту номера (решения 8, 9)
AVITO_OIL_BRAND_BY_NUMBER = (("FELIX", "Felix"), ("РОСДОТ", "Rosdot"))
VOLUME_SUM = re.compile(r"(\d+(?:[.,]\d+)?)\s*л\.?\s*\+\s*(\d+(?:[.,]\d+)?)\s*л", re.IGNORECASE)
VOLUME_ONE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(л|кг)(?![а-яё])", re.IGNORECASE)
SAE_IN_TEXT = re.compile(r"\b(\d{1,2})W-?(\d{2,3})\b")
GL_IN_TEXT = re.compile(r"\bGL-?(\d)\b")
DOT_IN_TEXT = re.compile(r"(?:DOT|ДОТ)\s*-?\s*(\d(?:\.\d)?\+?)")
SPEC_TOKEN = re.compile(r"[A-Z0-9+\-]+(?:/[A-Z0-9+\-]+)*")

# Причины для списка на исправление
FIX_NO_OEM_NEW = "Нет OEM — новый товар, Авито не опубликует"
FIX_NO_OEM_USED = "Нет OEM — б/у, необязательно"
FIX_OEM_CLEANED = "OEM взят из описания или очищен от текста"
FIX_DEFAULT_CATEGORY = "Категория по умолчанию"
FIX_BRAND_NOT_FOUND = "Бренд не найден в справочнике Авито"
FIX_TITLE_CUT = "Title обрезан до 100 символов"
FIX_OIL_NO_VOLUME = "Масло/жидкость: нет объёма в названии — не выгружено"
FIX_OIL_NO_SAE = "Масло: нет SAE в номере — не выгружено"
FIX_OIL_NO_SPEC = "Масло: нет API/ACEA — добавить в справочник масел, не выгружено"
FIX_OIL_NO_ATF_API = "Трансмиссионное масло: нет ATF/API — добавить в справочник масел, не выгружено"
FIX_OIL_NO_DOT = "Тормозная жидкость: нет DOT — не выгружено"
FIX_OIL_NO_COLOR = "Антифриз: нет цвета в названии — не выгружено"
FIX_OIL_NO_ASTM = "Антифриз: нет ASTM — добавить в справочник масел, не выгружено"
FIX_OIL_BRAND = "Бренд не найден в справочнике Авито для масел"
AVITO_TOFIX_HEADER = ("id в 1С", "Название", "Номер в 1С", "Причина", "Что подставлено")

AVITO_NEW = "Новое"
AVITO_USED = "Б/у"
AVITO_TITLE_MAX = 100  # Авито пишет про 50, решили ставить 100 (09.12)
AVITO_TITLE_SKIP = {"(ПИФ)", "на восстановление"}
TITLE_SPLIT = re.compile(r"(?<!\d),|,(?!\d)")
AVITO_OEM_TRANSLATE = str.maketrans("АВЕКМНОРСТХ", "ABEKMHOPCTX")
AVITO_OEM_PATTERN = re.compile(r"(?=.*\d)[A-Z0-9-]+")
AVITO_OEM_MAX = 50
AVITO_OEM_LETTER = re.compile(r"[A-Z]")
OEM_IN_TEXT = re.compile(r"\b[A-Z0-9]{4}-\d{2}-[A-Z0-9]{2,}\b")
AVITO_DEFAULT_BRAND = "MAZDA"
AVITO_BRAND_PLACEHOLDERS = {"Контракт", "Капремонт", "Переборка", "Прокачана", "Ручная работа",
                            "Обслужена", "ЗОН", "V&V", "ХЗ", "Китай", "Тайвань", "Россия", "Польша"}
AVITO_BRAND_ALIASES = {"KIA": "Hyundai-KIA", "HYUNDAI": "Hyundai-KIA", "FAW-TOKICO": "Tokico",
                       "MAGTECHNIK": "MAGTECHNIC", "SANGSIN": "Sangsin brake", "N-ROCKY": "ROCKY",
                       "Орион (Барнаул)": "Орион", "Klakson": "Autoklakson", "Unevix": "Unevix Plastic auto",
                       "TRANSMASTER": "TRANSMASTER UNIVERSAL", "Nippon Motor": "NIPPONMOTORS",
                       "Kashiyama": "MKKASHIYAMA", "LYNX": "LYNXauto", "Maruichi":  "1-56 (Maruichi)",
                       "СтартВольт": "STARTVOLT", "Segmatik": "Segmatic", "Lian Touh": "LIANTUOH",
                       "EP": "EVERPOWER", "MITSU": "MITSUBISHI HEAVY INDUSTRIES", "ТУРБО Инженерик": "TURBOENGINEERING",
                       "SPACO": "SPACODIESEL", "Country": "Delfin Group",
                       "AMC": "AMC Filter"}
AVITO_DEFAULT_CATEGORY = ("Трансмиссия и привод", "КПП в сборе")
AVITO_GROUPS = {
    "09": ("Кузов", "Замки"),
    "10": ("Двигатель", "Блок цилиндров, головка, картер"),
    "11": ("Двигатель", "Поршни, шатуны, кольца"),
    "12": ("Двигатель", "Ремни, цепи, элементы ГРМ"),
    "13": ("Двигатель", "Впускная система"),
    "14": ("Двигатель", "Масляный насос, система смазки"),
    "15": ("Система охлаждения", None),
    "16": ("Трансмиссия и привод", "Сцепление"),
    "17": ("Трансмиссия и привод", "КПП в сборе"),
    "18": ("Электрооборудование", None),
    "19": ("Трансмиссия и привод", "КПП в сборе"),
    "25": ("Трансмиссия и привод", "Приводные валы, полуоси и ШРУСы"),
    "26": ("Тормозная система", None),
    "27": ("Трансмиссия и привод", "Дифференциал"),
    "28": ("Подвеска", None),
    "32": ("Рулевое управление", None),
    "33": ("Тормозная система", None),
    "34": ("Подвеска", None),
    "37": ("Подвеска", None),
    "38": ("Подвеска", None),
    "39": ("Двигатель", "Крепление двигателя"),
    "40": ("Топливная и выхлопная системы", None),
    "41": ("Трансмиссия и привод", "Сцепление"),
    "42": ("Топливная и выхлопная системы", None),
    "43": ("Тормозная система", None),
    "44": ("Тормозная система", None),
    "45": ("Тормозная система", None),
    "46": ("Трансмиссия и привод", "Переключение передач"),
    "50": ("Кузов", "Бамперы"),
    "51": ("Автосвет", None),
    "52": ("Кузов", "Капот"),
    "53": ("Кузов", "Крылья и арки"),
    "55": ("Салон", None),
    "57": ("Салон", None),
    "58": ("Кузов", "Двери"),
    "61": ("Система охлаждения", None),
    "62": ("Кузов", "Крышка, дверь багажника"),
    "63": ("Стёкла", None),
    "66": ("Электрооборудование", None),
    "67": ("Электрооборудование", None),
    "68": ("Салон", None),
    "69": ("Кузов", "Зеркала"),
    "72": ("Кузов", "Двери"),
    "78": ("Кузов", "Молдинги, накладки, спойлеры"),
    "90": ("Кузов", "Брызговики"),
}
AVITO_NAME_RULES = [
    ("реле-регулятор генератора", ("Двигатель", "Генераторы, стартеры")),
    ("стартер", ("Двигатель", "Генераторы, стартеры")),
    ("генератор", ("Двигатель", "Генераторы, стартеры")),
    ("кулак поворотный", ("Подвеска", None)),
    ("цапфа", ("Подвеска", None)),
    ("козырек солнцезащитный", ("Салон", None)),
    ("ручка салонная", ("Салон", None)),
    ("маховик", ("Двигатель", "Коленвал, маховик")),
    ("ремень ручейковый", ("Двигатель", "Приводные ремни, натяжители")),
    ("решетка радиатора", ("Кузов", "Решетка радиатора")),
    ("подкрылок", ("Кузов", "Крылья и арки")),
    ("защита", ("Кузов", "Защита")),
    ("брызговик", ("Кузов", "Брызговики")),
    ("раздатка", ("Трансмиссия и привод", "Раздаточная коробка")),
    # По отчёту проверки Авито 09.12: категории, которые Авито определяет по названию сам
    ("катушка зажигания", ("Двигатель", "Катушка зажигания, свечи, электрика")),
    ("решетка дворников", ("Кузов", "Молдинги, накладки, спойлеры")),
    ("форсунка топливная", ("Топливная и выхлопная системы", None)),
    ("проводка форсунок", ("Топливная и выхлопная системы", None)),
    ("плафон освещения салона", ("Салон", None)),
    ("лампа в щиток приборов", ("Автосвет", None)),
    ("электрокорректор фары", ("Автосвет", None)),
    ("подсветка номера", ("Электрооборудование", None)),
    ("провод датчика", ("Электрооборудование", None)),
    ("разъем", ("Электрооборудование", None)),
    ("выключатель концевой", ("Салон", None)),
]


logger = logging.getLogger(__name__)

# Функция перевода состояния в формат Авито
def avito_condition(state: str) -> str:
    if state == "Новый":
        return AVITO_NEW
    elif state == "Б/У":
        return AVITO_USED
    else:
        return state

# Функция формирования заголовка объявления
def avito_title(name: str) -> str:
    # Делим по запятым, кроме десятичных («0,910 л»)
    name_string = TITLE_SPLIT.split(name)
    name_without_skip = []
    # Выбрасываем ненужные части
    for elem in name_string:
        if elem.strip() and elem.strip() not in AVITO_TITLE_SKIP:
            name_without_skip.append(elem.strip())
    # Собираем название
    parts = []
    for elem in name_without_skip:
        if len(", ".join(parts + [elem])) > AVITO_TITLE_MAX:
            break
        else:
            parts.append(elem)
    if len(parts) == 0:
        return name[:AVITO_TITLE_MAX].strip()

    return ", ".join(parts)

# Функция приведения одной строки к формату OEM (или None)
def clean_oem(text: str | None) -> str | None:
    if text is None:
        return None
    text = text.upper()
    text = text.translate(AVITO_OEM_TRANSLATE)
    # Обрезки строки
    text = text.partition(",")[0].strip()
    text = text.partition("(")[0].strip()
    text = text.partition("+")[0].strip()
    text = text.partition(" ")[0].strip()
    # Замена точке на тире
    text = text.replace(".",  "-")
    text = text.replace("/",  "-")
    text = text.strip("-")
    if len(text) > AVITO_OEM_MAX or not AVITO_OEM_PATTERN.fullmatch(text):
        return None
    return text

# Функция определения OEM позиции
def avito_oem(number: str | None, description: str | None) -> str | None:
    oem = clean_oem(number)
    if oem is not None:
        return oem
    if description is not None:
        description = description.upper()
        description = description.translate(AVITO_OEM_TRANSLATE)

        match = OEM_IN_TEXT.search(description)
        if match is not None:
            return clean_oem(match.group())

    if number is not None:
        rest = re.sub(r"[А-Яа-яЁё]", "", number)  # убрать кириллицу
        oem = clean_oem(rest)
        # Остаток текста считаем номером, только если в нём есть латинская буква
        # (иначе «Пробег 41580км» превращается в 41580)
        if oem is not None and AVITO_OEM_LETTER.search(oem):
            return oem
    return None

# Функция нормализации бренда
def normalize_brand(brand: str | None) -> str | None:
    if brand is None:
        return None
    brand = brand.lower()
    brand = re.sub(r"[^0-9a-zа-яё]", "", brand)
    return brand

# Функция загрузки справочника брендов Авито
def load_avito_brands(path: Path) -> dict[str, str]:
    file = ET.parse(path).findall("Brand")
    return_dict = {}
    for elem in file:
        return_dict[normalize_brand(elem.text)] = elem.text
    return return_dict

# Строка списка на исправление
class AvitoFix(NamedTuple):
    id_in_1c: int
    name: str
    number: str | None
    reason: str
    replacement: str

# Спецификации масла из справочника
class OilSpec(NamedTuple):
    name: str
    api: list[str]
    acea: list[str]

# Нормализация номера масла для поиска в справочнике: верхний регистр, без дефисов и лишних пробелов
def normalize_oil_number(number: str | None) -> str:
    if number is None:
        return ""
    number = number.upper().replace("-", "")
    return " ".join(number.split())

# Функция загрузки справочника спецификаций масел
def load_oil_specs(path: Path) -> dict[str, OilSpec]:
    with open(path, encoding="utf-8") as file:
        data = json.load(file)["by_number"]
    return_dict = {}
    for key, value in data.items():
        return_dict[normalize_oil_number(key)] = OilSpec(value["name"], list(value["api"]), list(value["acea"]))
    return return_dict

# Поиск масла в справочнике по номеру: побеждает самый длинный совпавший ключ
def find_oil_spec(number: str | None, specs: dict[str, OilSpec]) -> OilSpec | None:
    normalized_number = normalize_oil_number(number)
    found = [key for key in specs if key and key in normalized_number]
    if not found:
        return None
    return specs[max(found, key=len)]

# Функция загрузки правил ATF: признак в названии -> стандарты ATF
def load_atf_rules(path: Path) -> dict[str, list[str]]:
    with open(path, encoding="utf-8") as file:
        data = json.load(file)["atf_by_name"]
    return {key.upper(): list(value) for key, value in data.items()}

# Стандарты ATF по названию: все совпавшие правила, без повторов, в порядке справочника
def find_atf(name: str | None, rules: dict[str, list[str]]) -> list[str]:
    if name is None:
        return []
    upper_name = name.upper()
    result = []
    for key, values in rules.items():
        if key in upper_name:
            for value in values:
                if value not in result:
                    result.append(value)
    return result

# Функция загрузки стандартов ASTM охлаждающих жидкостей: фрагмент номера -> стандарты ASTM
def load_astm_rules(path: Path) -> dict[str, list[str]]:
    with open(path, encoding="utf-8") as file:
        data = json.load(file)["astm_by_number"]
    return {normalize_oil_number(key): list(value) for key, value in data.items()}

# Стандарты ASTM по номеру: самый длинный совпавший ключ
def find_astm(number: str | None, rules: dict[str, list[str]]) -> list[str]:
    normalized_number = normalize_oil_number(number)
    found = [key for key in rules if key and key in normalized_number]
    if not found:
        return []
    return rules[max(found, key=len)]

# Функция загрузки справочника значений Авито (ATF, API, ACEA, SAE): <...Values><Тег>значение</Тег>
def load_avito_values(path: Path, tag: str) -> set[str]:
    return {elem.text for elem in ET.parse(path).findall(tag)}

# Справочники для масел и жидкостей
class AvitoOils(NamedTuple):
    specs: dict[str, OilSpec]
    atf: dict[str, list[str]]
    astm: dict[str, list[str]]
    api: set[str]
    acea: set[str]
    sae_motor: set[str]
    templates: dict[str, dict[str, list[str]]]

# Функция загрузки всех справочников масел
def load_avito_oils() -> AvitoOils:
    with open(AVITO_OILS_TEMPLATES_FILE, encoding="utf-8") as file:
        templates = json.load(file)
    return AvitoOils(specs=load_oil_specs(AVITO_OILS_SPECS_FILE),
                     atf=load_atf_rules(AVITO_OILS_SPECS_FILE),
                     astm=load_astm_rules(AVITO_OILS_SPECS_FILE),
                     api=load_avito_values(AVITO_API_FILE, "API"),
                     acea=load_avito_values(AVITO_ACEA_FILE, "ACEA"),
                     sae_motor=load_avito_values(AVITO_SAE_MOTOR_FILE, "SAE"),
                     templates=templates)

# Тип товара масла/жидкости по названию (None — не масло или не выгружается)
def avito_oil_kind(name: str) -> str | None:
    for prefix, kind in AVITO_OIL_KINDS:
        if name.startswith(prefix):
            return kind
    return None

# Проверка: масло/жидкость не выгружается (исключённые позиции и целые бочки)
def avito_oil_excluded(name: str) -> bool:
    if name.startswith(AVITO_OIL_EXCLUDED):
        return True
    lower_name = name.lower()
    return OIL_BARREL in lower_name and OIL_DRAFT not in lower_name

# Число из текста: «0,910» -> 0.91
def _to_float(text: str) -> float:
    return float(text.replace(",", "."))

# Объём в литрах из названия: розлив -> 1 л, «4л+1л» -> 5, кг антифриза считаем литрами (5 кг -> 5 л, 17.12)
def oil_volume_liters(name: str) -> float | None:
    if OIL_DRAFT in name.lower():
        return OIL_DRAFT_VOLUME
    match = VOLUME_SUM.search(name)
    if match:
        return _to_float(match.group(1)) + _to_float(match.group(2))
    match = VOLUME_ONE.search(name)
    if match is None:
        return None
    return _to_float(match.group(1))

# Ближайшее значение объёма из справочника Авито («0,5 л»)
def avito_volume(liters: float, volumes: list[str]) -> str:
    def to_liters(value: str) -> float:
        return _to_float(value.split()[0])
    return min(volumes, key=lambda value: (abs(to_liters(value) - liters), to_liters(value)))

# SAE из текста: «5W30» -> «5W-30», только если значение есть в справочнике
def oil_sae(text: str | None, allowed: set[str]) -> str | None:
    if not text:
        return None
    for match in SAE_IN_TEXT.finditer(text.upper()):
        value = f"{match.group(1)}W-{match.group(2)}"
        if value in allowed:
            return value
    return None

# Значения справочника, найденные в тексте: целиком («SN/CF») или по частям («SN/GF-5» -> SN, GF-5)
def oil_spec_values(text: str | None, allowed: set[str]) -> list[str]:
    if not text:
        return []
    result = []
    for token in SPEC_TOKEN.findall(text.upper()):
        parts = [token] if token in allowed else token.split("/")
        for part in parts:
            if part in allowed and part not in result:
                result.append(part)
    return result

# API трансмиссионного масла: GL-4/GL-5 (в названии бывает «GL4»)
def oil_gl(text: str | None, allowed: set[str]) -> list[str]:
    if not text:
        return []
    result = []
    for match in GL_IN_TEXT.finditer(text.upper()):
        value = f"GL-{match.group(1)}"
        if value in allowed and value not in result:
            result.append(value)
    return result

# DOT тормозной жидкости: «РосДот - 4» -> «DOT 4»
def oil_dot(text: str | None) -> str | None:
    if not text:
        return None
    match = DOT_IN_TEXT.search(text.upper())
    if match is None:
        return None
    value = f"DOT {match.group(1)}"
    return value if value in AVITO_DOT_VALUES else None

# Цвет антифриза из названия
def coolant_color(name: str) -> str | None:
    lower_name = name.lower().replace("ё", "е")
    for stem, color in AVITO_COOLANT_COLORS:
        if stem in lower_name:
            return color
    return None

# Бренд масла: по номеру (Felix, Rosdot), иначе общее правило; проверка по справочнику типа
def oil_brand(product: Products, brands: dict[str, str], allowed: list[str]) -> tuple[str, bool]:
    number = (product.number or "").upper()
    brand = None
    for fragment, value in AVITO_OIL_BRAND_BY_NUMBER:
        if fragment in number:
            brand = value
            break
    if brand is None:
        brand = avito_brand(product.producer, brands)
    allowed_by_key = {normalize_brand(value): value for value in allowed}
    key = normalize_brand(brand)
    if key in allowed_by_key:
        return allowed_by_key[key], True
    return brand, False

# Поле с несколькими значениями: <Tag><Option>…</Option></Tag>
def add_options(ad: ET.Element, tag: str, values: list[str]) -> None:
    field = ET.SubElement(ad, tag)
    for value in values:
        ET.SubElement(field, "Option").text = value

# Поля конкретного типа масла. Возвращает список полей (тег, значение) или причину, почему не выгружается
def oil_fields(product: Products, kind: str, brands: dict[str, str],
               oils: AvitoOils) -> tuple[list[tuple[str, str | list[str]]], str | None, bool]:
    template = oils.templates.get(kind, {})
    fields: list[tuple[str, str | list[str]]] = []
    brand_found = True
    if "brands" in template:
        brand, brand_found = oil_brand(product, brands, template["brands"])
        fields.append(("Brand", brand))
    if "volumes" in template:
        liters = oil_volume_liters(product.name)
        if liters is None:
            return [], FIX_OIL_NO_VOLUME, brand_found
        volume = avito_volume(liters, template["volumes"])
    text = f"{product.number or ''} {product.name}"

    if kind == OIL_MOTOR:
        sae = oil_sae(text, oils.sae_motor)
        if sae is None:
            return [], FIX_OIL_NO_SAE, brand_found
        spec = find_oil_spec(product.number, oils.specs)
        api = oil_spec_values(product.number, oils.api)
        acea = oil_spec_values(product.number, oils.acea)
        if spec is not None:
            api += [value for value in spec.api if value not in api]
            acea += [value for value in spec.acea if value not in acea]
        if not api and not acea:
            return [], FIX_OIL_NO_SPEC, brand_found
        fields += [("SAE", sae), ("Volume", volume)]
        if acea:
            fields.append(("ACEA", acea))
        if api:
            fields.append(("API", api))
    elif kind == OIL_TRANSMISSION:
        atf = find_atf(product.name, oils.atf)
        api = oil_gl(text, oils.api)
        if not atf and not api:
            return [], FIX_OIL_NO_ATF_API, brand_found
        sae = SAE_NOT_CLASSIFIED if atf else oil_sae(text, set(template.get("sae", [])))
        if sae is None:
            return [], FIX_OIL_NO_SAE, brand_found
        fields += [("SAE", sae), ("Volume", volume)]
        if atf:
            fields.append(("ATF", atf))
        if api:
            fields.append(("API", api))
    elif kind == OIL_BRAKE:
        dot = oil_dot(text)
        if dot is None:
            return [], FIX_OIL_NO_DOT, brand_found
        fields += [("Volume", volume), ("DOT", dot)]
    elif kind == OIL_COOLANT:
        color = coolant_color(product.name)
        if color is None:
            return [], FIX_OIL_NO_COLOR, brand_found
        astm = find_astm(product.number, oils.astm)
        if not astm:
            return [], FIX_OIL_NO_ASTM, brand_found
        fields += [("Color", color), ("Volume", volume), ("ASTM", astm)]
    return fields, None, brand_found

# Функция создания объявления масла/жидкости. ad = None — позиция не выгружается (причина в fixes)
def build_avito_oil_offer(product: Products,
                          photo_urls: list[str],
                          brands: dict[str, str],
                          kind: str,
                          oils: AvitoOils) -> tuple[ET.Element | None, list[AvitoFix]]:
    def fix(reason: str, replacement: str) -> AvitoFix:
        return AvitoFix(product.id_in_1c, product.name, product.number, reason, replacement)

    fields, reason, brand_found = oil_fields(product, kind, brands, oils)
    if reason is not None:
        return None, [fix(reason, "")]

    title = avito_title(product.name)
    ad = ET.Element("Ad")
    add_field(ad, "Id", product.id_in_1c)
    add_field(ad, "AdStatus", AVITO_AD_STATUS)
    add_field(ad, "ContactMethod", AVITO_CONTACT_METHOD)
    add_field(ad, "ManagerName", AVITO_MANAGER_NAME)
    add_field(ad, "ContactPhone", AVITO_CONTACT_PHONE)
    add_field(ad, "Address", AVITO_ADDRESS)
    add_field(ad, "Category", AVITO_CATEGORY)
    add_field(ad, "GoodsType", AVITO_OILS_GOODS_TYPE)
    add_field(ad, "ProductType", kind)
    add_field(ad, "AdType", AVITO_AD_TYPE)
    add_field(ad, "Title", title)
    add_field(ad, "Condition", avito_condition(product.state))
    add_field(ad, "Price", product.price)
    images = ET.SubElement(ad, "Images")
    for url in photo_urls:
        ET.SubElement(images, "Image", url=url)
    add_field(ad, "Availability", AVITO_AVAILABILITY)
    for tag, value in fields:
        if isinstance(value, list):
            add_options(ad, tag, value)
        else:
            add_field(ad, tag, value)
    add_field(ad, "CountryExpedition", AVITO_COUNTRY)
    add_field(ad, "Description", avito_description(product))

    fixes = []
    if not brand_found:
        fixes.append(fix(FIX_OIL_BRAND, dict(fields).get("Brand", "")))
    if len(product.name) > AVITO_TITLE_MAX:
        fixes.append(fix(FIX_TITLE_CUT, title))
    return ad, fixes

# Функция обработки производителя для прайс-листа
def avito_brand(producer: str | None, brands: dict[str, str]) -> str:
    if producer is None:
        return AVITO_DEFAULT_BRAND
    if producer in AVITO_BRAND_PLACEHOLDERS:
        return AVITO_DEFAULT_BRAND
    if producer in AVITO_BRAND_ALIASES:
        return AVITO_BRAND_ALIASES[producer]
    normalized_brand = normalize_brand(producer)
    if normalized_brand in brands:
        return brands[normalized_brand]
    return AVITO_DEFAULT_BRAND

# Определение категории по правилам и названию
def avito_category(name: str, tab: str | None) -> tuple[str, str | None, bool]:
    for word, category in AVITO_NAME_RULES:
        if word in name.lower().replace("ё", "е"):
            return category[0], category[1], False
    if tab and tab[:2] in AVITO_GROUPS:
        category = AVITO_GROUPS[tab[:2]]
        return category[0], category[1], False
    return AVITO_DEFAULT_CATEGORY[0], AVITO_DEFAULT_CATEGORY[1], True

# Функция приведения названия
def avito_name_key(name: str) -> str:
    name = name.split(",")[0]
    name = name.strip().lower().replace("ё", "е")
    return name

# Определение вкладки по ключу названия
def build_avito_tab_index(products: list[Products]) -> dict[str, str]:
    result = {}
    for product in products:
        if not product.tab:
            continue
        key = avito_name_key(product.name)
        if key not in result:
            result[key] = product.tab
    return result


# Функция формирования описания объявления
def avito_description(product: Products) -> str:
    if product.producer in AVITO_PRODUCER_PHRASES:
        text = AVITO_PRODUCER_PHRASES[product.producer]
    elif product.description and product.description.strip():
        text = product.description.strip()
    else:
        text = NO_DESCRIPTION_PHRASE
    header = f"{product.name}\nНомер в программе: {product.id_in_1c}\n\n"
    description = header + INITIAL_PHRASE + text + END_PHRASE
    return description[:AVITO_DESCRIPTION_MAX]

# Функция создания объявления и списка причин на исправление
def build_avito_offer(product: Products,
                      photo_urls: list[str],
                      brands: dict[str, str],
                      tab: str | None) -> tuple[ET.Element, list[AvitoFix]]:
    title = avito_title(product.name)
    oem = avito_oem(product.number, product.description)
    brand = avito_brand(product.producer, brands)
    category, subtype, is_default = avito_category(product.name, tab)

    ad = ET.Element("Ad")
    add_field(ad, "Id", product.id_in_1c)
    add_field(ad, "AdStatus", AVITO_AD_STATUS)
    add_field(ad, "ContactMethod", AVITO_CONTACT_METHOD)
    add_field(ad, "ManagerName", AVITO_MANAGER_NAME)
    add_field(ad, "ContactPhone", AVITO_CONTACT_PHONE)
    add_field(ad, "Address", AVITO_ADDRESS)
    add_field(ad, "Category", AVITO_CATEGORY)
    add_field(ad, "GoodsType", AVITO_GOODS_TYPE)
    add_field(ad, "ProductType", AVITO_PRODUCT_TYPE)
    add_field(ad, "AdType", AVITO_AD_TYPE)
    add_field(ad, "SparePartType", category)
    if subtype is not None:
        add_field(ad, AVITO_SUBTYPE_TAGS[category], subtype)
    add_field(ad, "Title", title)
    add_field(ad, "Condition", avito_condition(product.state))
    add_field(ad, "Price", product.price)
    images = ET.SubElement(ad, "Images")
    for url in photo_urls:
        ET.SubElement(images, "Image", url=url)
    add_field(ad, "Availability", AVITO_AVAILABILITY)
    if oem is not None:
        add_field(ad, "OEM", oem)
    add_field(ad, "Brand", brand)
    add_field(ad, "CountryExpedition", AVITO_COUNTRY)
    add_field(ad, "Description", avito_description(product))

    # Причины на исправление
    def fix(reason: str, replacement: str) -> AvitoFix:
        return AvitoFix(product.id_in_1c, product.name, product.number, reason, replacement)

    fixes = []
    if oem is None:
        if product.state == "Новый":
            fixes.append(fix(FIX_NO_OEM_NEW, ""))
        else:
            fixes.append(fix(FIX_NO_OEM_USED, ""))
    elif clean_oem(product.number) is None:
        fixes.append(fix(FIX_OEM_CLEANED, oem))
    if is_default:
        fixes.append(fix(FIX_DEFAULT_CATEGORY, f"{category} / {subtype}"))
    if (product.producer
            and product.producer not in AVITO_BRAND_PLACEHOLDERS
            and product.producer not in AVITO_BRAND_ALIASES
            and normalize_brand(product.producer) not in brands):
        fixes.append(fix(FIX_BRAND_NOT_FOUND, brand))
    if len(product.name) > AVITO_TITLE_MAX:
        fixes.append(fix(FIX_TITLE_CUT, title))
    return ad, fixes

# Проверка: позиция не выгружается на Авито. Без справочников масел (oils_enabled=False) масла не выгружаются
def avito_skip(product: Products, oils_enabled: bool = False) -> bool:
    if SERVICE in product.name:
        return True
    if product.availability == ON_REQUEST:
        return True
    if product.id_in_1c in AVITO_EXCLUDED_IDS:
        return True
    if not oils_enabled:
        return product.name.startswith(AVITO_OIL_PREFIXES)
    if avito_oil_excluded(product.name):
        return True
    # Прочие «Масло…/Жидкость…» без известного типа — не выгружаем
    return product.name.startswith(AVITO_OIL_PREFIXES) and avito_oil_kind(product.name) is None

# Функция сборки прайс-листа и списка на исправление
def build_avito_pricelist(products: list[Products],
                          photo_index: dict[int, list[str]],
                          brands: dict[str, str],
                          oils: AvitoOils | None = None) -> tuple[ET.Element, list[AvitoFix]]:
    products = [product for product in products if not avito_skip(product, oils is not None)]
    tab_index = build_avito_tab_index(products)

    root = ET.Element("Ads", formatVersion="3", target="Avito.ru")
    to_fix = []
    for product in products:
        photos = photo_index.get(product.id_in_1c, [])
        kind = avito_oil_kind(product.name) if oils is not None else None
        if kind is not None:
            ad, fixes = build_avito_oil_offer(product, photos, brands, kind, oils)
        else:
            tab = product.tab or tab_index.get(avito_name_key(product.name))
            ad, fixes = build_avito_offer(product, photos, brands, tab)
        if ad is not None:
            root.append(ad)
        to_fix.extend(fixes)
    return root, to_fix

# Запись списка на исправление в Excel
def write_avito_tofix(to_fix: list[AvitoFix], path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "На исправление"
    sheet.append(AVITO_TOFIX_HEADER)
    # Сначала то, что Авито не опубликует, остальное — в прежнем порядке
    for row in sorted(to_fix, key=lambda row: row.reason != FIX_NO_OEM_NEW):
        sheet.append(tuple(row))
    tmp_path = path.with_suffix(".tmp")
    workbook.save(tmp_path)
    os.replace(tmp_path, path)

# Функция сборщика прайс-листа Авито
def create_avito_pricelist(session: Session) -> tuple[int, int]:
    settings = get_settings()
    photo_index = build_photo_index(Path(settings.photos_folder), settings.photos_url)
    brands = load_avito_brands(AVITO_BRANDS_FILE)
    oils = load_avito_oils()
    products = load_active_products(session)
    photo_index = with_epc(photo_index, build_epc_index(Path(settings.photos_folder), settings.photos_url),
                           products, epc_for_marketplaces)
    pricelist, to_fix = build_avito_pricelist(products, photo_index, brands, oils)

    folder = Path(settings.pricelists_folder)
    write_xml(pricelist, folder / AVITO_FILE)
    write_avito_tofix(to_fix, folder / AVITO_TOFIX_FILE)
    return len(pricelist), len({row.id_in_1c for row in to_fix})
