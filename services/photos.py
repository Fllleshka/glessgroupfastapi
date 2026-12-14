import json
import logging
import os
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PureWindowsPath

from openpyxl import Workbook
from PIL import Image, ImageOps, UnidentifiedImageError

from services.smb import connect_windows_share, SmbError

# Папка, куда кладовщики складывают папки с фото; лежит в MAIN1CFOLDER рядом с папками 1–5
INBOX_NAME = "фото товара для выгрузки на сайт"
# Сколько фото у позиции: по одному в папках 1–5
PHOTO_SLOTS = 5
# Папку, которую меняли меньше 10 минут назад, не трогаем: её ещё заполняют
QUIET_PERIOD = timedelta(minutes=10)
# Напоминание о битом фото — через сутки после первого уведомления
REMIND_AFTER = timedelta(hours=24)
# Размеры как в старом коде: вписываем в 1920×1440 и обрезаем по высоте до 1080
MAX_WIDTH, MAX_HEIGHT, CROP_HEIGHT = 1920, 1440, 1080
JPEG_QUALITY = 95
# Служебные файлы Windows и macOS — не фото
SYSTEM_FILES = {"thumbs.db", "desktop.ini", ".ds_store"}
# Отчёт сравнения 215 и 35
COMPARE_FILE = "comparephotos.xlsx"

REASON_NOT_NUMBER = "имя не номер"
REASON_EMPTY = "пустая"
REASON_BUSY = "папку меняют прямо сейчас"

# Ошибки, по которым фото считаем битым
BROKEN_ERRORS = (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError)

logger = logging.getLogger(__name__)


class PhotoFolderError(Exception):
    """Нет папки с фото или к ней нет доступа"""


# Битое фото, о котором пора написать в Telegram
@dataclass
class BrokenPhoto:
    number: str
    file: str
    since: datetime
    reminder: bool = False


# Разобранная позиция: номер, сколько фото и владелец файлов в Windows (кто загрузил)
@dataclass
class Upload:
    number: str
    photos: int
    sid: str | None = None
    account: str | None = None


# Итог одного разбора
@dataclass
class ParseReport:
    processed: list[tuple[str, int]] = field(default_factory=list)   # (номер, сколько фото)
    skipped: list[tuple[str, str]] = field(default_factory=list)     # (папка, причина)
    trimmed: list[tuple[str, int]] = field(default_factory=list)     # (номер, сколько было фото)
    broken: list[BrokenPhoto] = field(default_factory=list)          # о чём написать сейчас
    errors: list[tuple[str, str]] = field(default_factory=list)      # (номер, ошибка записи)
    uploads: list[Upload] = field(default_factory=list)              # кто загрузил разобранные позиции

    @property
    def photos(self) -> int:
        return sum(count for _, count in self.processed)


# Служебный файл или скрытый (начинается с точки, ~$ — временные файлы Office)
def is_system(path: Path) -> bool:
    name = path.name.lower()
    return name in SYSTEM_FILES or name.startswith(".") or name.startswith("~$")


# Файлы папки без служебных, по имени без учёта регистра
def photo_files(folder: Path) -> list[Path]:
    files = [f for f in folder.iterdir() if f.is_file() and not is_system(f)]
    return sorted(files, key=lambda f: f.name.lower())


# Имя папки — номер позиции из 1С
def is_number(name: str) -> bool:
    return name.isascii() and name.isdigit()


# Когда папку меняли последний раз: сама папка или любой файл в ней
def last_change(folder: Path, files: list[Path]) -> datetime:
    stamps = [folder.stat().st_mtime, *(f.stat().st_mtime for f in files)]
    return datetime.fromtimestamp(max(stamps))


# Сервер сетевого пути: \\192.168.20.215\фото товара\1\a.jpg → 192.168.20.215; локальный путь → None
def file_server(path: Path | str) -> str | None:
    anchor = PureWindowsPath(str(path)).anchor
    return anchor.strip("\\").split("\\")[0] if anchor.startswith("\\\\") else None


# Владелец файла в Windows: (SID, учётка DOMAIN\\login). Не на Windows или не удалось — (None, None);
# учётку не удалось определить (например, удалена) — (SID, None)
def file_owner(path: Path) -> tuple[str | None, str | None]:
    if sys.platform != "win32":
        return None, None
    try:
        import win32security

        descriptor = win32security.GetFileSecurity(str(path), win32security.OWNER_SECURITY_INFORMATION)
        sid = descriptor.GetSecurityDescriptorOwner()
        sid_text = win32security.ConvertSidToStringSid(sid)
    except Exception as e:
        logger.warning(f"Не удалось узнать владельца {path}: {type(e).__name__}")
        return None, None
    # Имя учётки спрашиваем у сервера, где лежит файл: учётки домена 215 (MAZDAOMSK) наш сервер не знает
    try:
        name, domain, _ = win32security.LookupAccountSid(file_server(path), sid)
        account = f"{domain}\\{name}" if domain else name
    except Exception:
        account = None
    return sid_text, account


# Подготовка фото: поворот по EXIF, RGB, вписать в 1920×1440, обрезать высоту до 1080 по центру
def convert_image(path: Path) -> Image.Image:
    with Image.open(path) as source:
        source.load()
        image = ImageOps.exif_transpose(source).convert("RGB")
    image.thumbnail((MAX_WIDTH, MAX_HEIGHT))
    if image.height > CROP_HEIGHT:
        top = (image.height - CROP_HEIGHT) // 2
        image = image.crop((0, top, image.width, top + CROP_HEIGHT))
    return image


# Запись <номер>.jpg в папку; старый файл с тем же номером в другом регистре (39430.JPG) удаляем,
# иначе Windows оставит старое имя. Пишем во временный файл и подменяем — сайт не увидит недописанный
def save_photo(image: Image.Image, folder: Path, number: str, names: dict[Path, set[str]] | None = None) -> None:
    target = folder / f"{number}.jpg"
    # Имена файлов папки — один раз за разбор (в папке тысячи фото, перебор по одному по сети — минуты)
    if names is None:
        names = {}
    if folder not in names:
        with os.scandir(folder) as entries:
            names[folder] = {entry.name for entry in entries}
    for old in [name for name in names[folder] if name.lower() == target.name and name != target.name]:
        (folder / old).unlink()
        names[folder].discard(old)
    temp = folder / f"{number}.jpg.tmp"
    image.save(temp, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    os.replace(temp, target)
    names[folder].add(target.name)


# Подключить сетевые папки 215 и 35 под FASTAPISMBUSER (у учётки пула IIS доступа к 215 нет)
def connect_folders(*roots: Path) -> None:
    for root in roots:
        try:
            connect_windows_share(str(root))
        except SmbError as e:
            raise PhotoFolderError(str(e)) from e


# Есть ли папка; ошибка доступа (неверный логин, сервер недоступен) — понятное сообщение, а не 500
def folder_exists(folder: Path) -> bool:
    try:
        return folder.is_dir()
    except OSError as e:
        raise PhotoFolderError(f"Нет доступа к папке {folder}: {e.strerror or e}") from e


# Папки 1–5 должны быть на месте
def check_slots(root: Path) -> None:
    if not folder_exists(root):
        raise PhotoFolderError(f"Нет доступа к папке {root}")
    missing = [str(slot) for slot in range(1, PHOTO_SLOTS + 1) if not (root / str(slot)).is_dir()]
    if missing:
        raise PhotoFolderError(f"В {root} нет папок: {', '.join(missing)}")


# Битые фото между разборами: первый раз молчим, второй подряд — уведомление, через сутки — напоминание.
# state: {номер: {"since": ..., "notified": ..., "reminded": ...}}; keep — папки, которые сейчас не
# проверяли (их меняют), их запись сохраняем
def update_broken_state(state: dict, broken_now: dict[str, str], keep: set[str],
                        now: datetime) -> tuple[dict, list[BrokenPhoto]]:
    new_state, alerts = {}, []
    for number, file in broken_now.items():
        entry = dict(state.get(number) or {"since": now.isoformat(), "notified": None, "reminded": False})
        since = datetime.fromisoformat(entry["since"])
        if number in state:
            if entry.get("notified") is None:
                alerts.append(BrokenPhoto(number, file, since))
                entry["notified"] = now.isoformat()
            elif not entry.get("reminded") and now - datetime.fromisoformat(entry["notified"]) >= REMIND_AFTER:
                alerts.append(BrokenPhoto(number, file, since, reminder=True))
                entry["reminded"] = True
        new_state[number] = entry
    for number in keep:
        if number in state and number not in new_state:
            new_state[number] = state[number]
    return new_state, alerts


# Разбор папки «фото товара для выгрузки на сайт»: каждая папка-номер → до 5 фото в папки 1–5
# на 215 (main) и на 35 (site), исходная папка удаляется. state — состояние битых фото с прошлого разбора
def process_inbox(main: Path, site: Path, state: dict, now: datetime,
                  owner_of: Callable[[Path], tuple[str | None, str | None]] | None = None) -> tuple[ParseReport, dict]:
    inbox = main / INBOX_NAME
    if not folder_exists(inbox):
        raise PhotoFolderError(f"Нет доступа к папке {inbox}")
    check_slots(main)
    check_slots(site)

    report = ParseReport()
    names: dict[Path, set[str]] = {}
    broken_now: dict[str, str] = {}
    busy: set[str] = set()

    for folder in sorted(inbox.iterdir(), key=lambda p: p.name.lower()):
        if not folder.is_dir():
            continue
        name = folder.name
        if not is_number(name):
            report.skipped.append((name, REASON_NOT_NUMBER))
            continue
        files = photo_files(folder)
        if not files:
            report.skipped.append((name, REASON_EMPTY))
            continue
        if now - last_change(folder, files) < QUIET_PERIOD:
            report.skipped.append((name, REASON_BUSY))
            busy.add(name)
            continue

        chosen = files[:PHOTO_SLOTS]
        images, bad = [], None
        for file in chosen:
            try:
                images.append(convert_image(file))
            except BROKEN_ERRORS:
                bad = file.name
                break
        if bad:
            broken_now[name] = bad
            report.skipped.append((name, f"битое фото {bad}"))
            continue
        # Кто загрузил — владелец первого фото; узнаём до удаления папки
        sid, account = (owner_of or file_owner)(chosen[0])

        try:
            for slot, image in enumerate(images, start=1):
                for root in (main, site):
                    save_photo(image, root / str(slot), name, names)
            shutil.rmtree(folder)
        except OSError as e:
            logger.warning(f"Фото {name}: не удалось записать: {e}")
            report.errors.append((name, str(e)))
            continue
        report.processed.append((name, len(images)))
        report.uploads.append(Upload(name, len(images), sid, account))
        if len(files) > PHOTO_SLOTS:
            report.trimmed.append((name, len(files)))

    new_state, report.broken = update_broken_state(state, broken_now, busy, now)
    return report, new_state


# Состояние битых фото между разборами (json в databasedata); испорченный файл — начинаем заново
def load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(path: Path, state: dict) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


# ---------- Сравнение 215 ↔ 35 ----------

# Расхождения одной папки (1–5). Имена файлов — как на 215 (only_main, different) или как на 35 (only_site)
@dataclass
class SlotDiff:
    slot: int
    only_main: list[str] = field(default_factory=list)    # нет на 35 — скопировать с 215
    only_site: list[str] = field(default_factory=list)    # есть только на 35 — удалить с 35
    different: list[str] = field(default_factory=list)    # одно имя, разный размер — заменить на 35
    wrong_case: list[tuple[str, str]] = field(default_factory=list)   # (машина, имя) не в нижнем регистре

    @property
    def total(self) -> int:
        return len(self.only_main) + len(self.only_site) + len(self.different) + len(self.wrong_case)


# Файлы папки: имя в нижнем регистре → файл
# Файлы папки: (имя, размер). Одним списком через os.scandir: на Windows имя и размер приходят
# вместе со списком папки, без отдельного запроса по сети на каждый файл. Нет папки — пустой список
def list_files(folder: Path) -> list[tuple[str, int]]:
    try:
        entries = os.scandir(folder)
    except FileNotFoundError:
        return []
    with entries:
        return [(entry.name, entry.stat().st_size) for entry in entries
                if entry.is_file() and not is_system(Path(entry.name))]


# Файлы по имени в нижнем регистре. Если есть и 600.JPG, и 600.jpg (бывает только не на Windows),
# здесь останется один — поэтому регистр проверяем по полному списку list_files
def files_by_name(files: list[tuple[str, int]]) -> dict[str, tuple[str, int]]:
    return {name.lower(): (name, size) for name, size in files}


def compare_slot(main: Path, site: Path, slot: int) -> SlotDiff:
    main_list, site_list = list_files(main / str(slot)), list_files(site / str(slot))
    main_files, site_files = files_by_name(main_list), files_by_name(site_list)
    diff = SlotDiff(slot)
    diff.only_main = sorted(main_files[key][0] for key in main_files.keys() - site_files.keys())
    diff.only_site = sorted(site_files[key][0] for key in site_files.keys() - main_files.keys())
    diff.different = sorted(main_files[key][0] for key in main_files.keys() & site_files.keys()
                            if main_files[key][1] != site_files[key][1])
    # Неправильное имя считаем на каждой машине отдельно — как его переименует синхронизация
    diff.wrong_case = sorted([("215", name) for name, _ in main_list if name != name.lower()] +
                             [("35", name) for name, _ in site_list if name != name.lower()])
    return diff


# Сравнение папок 1–5 на 215 и на 35. Папки 1–5 на 215 обязательны: без них сравнение
# показало бы «удалить всё с 35»
def compare_photos(main: Path, site: Path) -> list[SlotDiff]:
    check_slots(main)
    if not folder_exists(site):
        raise PhotoFolderError(f"Нет доступа к папке {site}")
    return [compare_slot(main, site, slot) for slot in range(1, PHOTO_SLOTS + 1)]


# Итог синхронизации одной папки
@dataclass
class SlotSync:
    slot: int
    copied: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    renamed: list[tuple[str, str]] = field(default_factory=list)   # (машина, старое имя)
    failed: list[tuple[str, str]] = field(default_factory=list)    # (имя, причина)

    @property
    def total(self) -> int:
        return len(self.copied) + len(self.replaced) + len(self.deleted) + len(self.renamed)


# Имена в нижний регистр. Через временное имя: на Windows переименование только регистра не всегда срабатывает
def lower_names(folder: Path, machine: str, result: SlotSync) -> None:
    for name, _ in list_files(folder):
        if name == name.lower():
            continue
        file = folder / name
        target = file.with_name(file.name.lower())
        try:
            if target.exists() and not target.samefile(file):
                result.failed.append((file.name, f"на {machine} есть и {file.name}, и {target.name}"))
                continue
            temp = file.with_name(file.name + ".rename")
            os.replace(file, temp)
            os.replace(temp, target)
            result.renamed.append((machine, file.name))
        except OSError as e:
            result.failed.append((file.name, str(e)))


# Приведение 35 к виду 215: имена в нижний регистр на обеих машинах, недостающее и отличающееся
# копируем с 215, лишнее удаляем с 35
def sync_photos(main: Path, site: Path) -> list[SlotSync]:
    check_slots(main)
    if not folder_exists(site):
        raise PhotoFolderError(f"Нет доступа к папке {site}")
    results = []
    for slot in range(1, PHOTO_SLOTS + 1):
        main_folder, site_folder = main / str(slot), site / str(slot)
        result = SlotSync(slot)
        try:
            site_folder.mkdir(exist_ok=True)
        except OSError as e:
            result.failed.append((f"папка {slot}", str(e)))
            results.append(result)
            continue
        lower_names(main_folder, "215", result)
        lower_names(site_folder, "35", result)
        diff = compare_slot(main, site, slot)
        actions = [(name, result.copied, "copy") for name in diff.only_main]
        actions += [(name, result.replaced, "copy") for name in diff.different]
        actions += [(name, result.deleted, "delete") for name in diff.only_site]
        for name, done, action in actions:
            try:
                if action == "copy":
                    temp = site_folder / f"{name}.tmp"
                    shutil.copy2(main_folder / name, temp)
                    os.replace(temp, site_folder / name)
                else:
                    (site_folder / name).unlink()
                done.append(name)
            except OSError as e:
                result.failed.append((name, str(e)))
        results.append(result)
    return results


# Полный список расхождений в Excel: папка, номер, файл, что сделать
def write_compare_excel(diffs: list[SlotDiff], path: Path) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Расхождения"
    sheet.append(["Папка", "Номер", "Файл", "Что не так", "Что сделать"])
    groups = [("only_main", "Нет на 35", "Скопировать с 215 на 35"),
              ("different", "Фото разные", "Заменить на 35 фото с 215"),
              ("only_site", "Есть только на 35", "Удалить с 35")]
    for diff in diffs:
        for attr, problem, action in groups:
            for name in getattr(diff, attr):
                sheet.append([diff.slot, Path(name).stem, name, problem, action])
        for machine, name in diff.wrong_case:
            sheet.append([diff.slot, Path(name).stem, name, f"Имя не в нижнем регистре на {machine}",
                          f"Переименовать в {name.lower()}"])
    for column, width in zip("ABCDE", (8, 12, 20, 26, 32)):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    temp = path.with_name(path.name + ".tmp")
    book.save(temp)
    os.replace(temp, path)
