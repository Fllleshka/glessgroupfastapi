import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path, PureWindowsPath

from config import get_settings
from services.avito import AVITO_FILE, AVITO_TOFIX_FILE
from services.doublegis import DOUBLEGIS_FILE
from services.drom import DROM_IN_STOCK_FILE, DROM_ON_REQUEST_FILE
from services.smb import smb_file_mtime, SmbError, SmbFileNotFoundError
from services.vk import VK_FILE

# Ночная проверка: обновились ли выгрузка 1С и прайс-листы. Ничего не запускает, только смотрит время изменения
# файлов. Файл, изменённый больше суток назад (или которого нет), считается необновлённым.

MAX_AGE = timedelta(hours=24)
PRICELIST_FILES = [DROM_IN_STOCK_FILE, DROM_ON_REQUEST_FILE, AVITO_FILE, AVITO_TOFIX_FILE, VK_FILE,
                   DOUBLEGIS_FILE]


# Проверенный файл: время изменения; missing — файла нет; error — почему не удалось проверить
@dataclass
class FileCheck:
    title: str
    modified: datetime | None = None
    missing: bool = False
    error: str | None = None

    def is_fresh(self, now: datetime) -> bool:
        return self.modified is not None and now - self.modified <= MAX_AGE


def local_mtime(path: Path) -> datetime:
    return datetime.fromtimestamp(os.stat(path).st_mtime)


# Время изменения через функцию stat; нет файла — missing, остальные ошибки доступа — error
def check_file(title: str, stat: Callable[[], datetime]) -> FileCheck:
    try:
        return FileCheck(title, modified=stat())
    except (FileNotFoundError, SmbFileNotFoundError):
        return FileCheck(title, missing=True)
    except (SmbError, OSError) as e:
        return FileCheck(title, error=str(e))


# Все семь файлов: выгрузка 1С (по SMB) и прайс-листы в PRICELISTSFOLDER
def check_files(products_mtime: Callable[[str], datetime] | None = None,
                pricelist_mtime: Callable[[Path], datetime] | None = None) -> list[FileCheck]:
    settings = get_settings()
    products_mtime = products_mtime or smb_file_mtime
    pricelist_mtime = pricelist_mtime or local_mtime
    products_title = f"Выгрузка 1С ({PureWindowsPath(settings.products_file).name})"
    checks = [check_file(products_title, lambda: products_mtime(settings.products_file))]
    folder = Path(settings.pricelists_folder)
    for name in PRICELIST_FILES:
        checks.append(check_file(name, lambda name=name: pricelist_mtime(folder / name)))
    return checks


def stale_files(checks: list[FileCheck], now: datetime) -> list[FileCheck]:
    return [check for check in checks if not check.is_fresh(now)]


# Функция статуса файла для дашборда: ok / stale / missing / error
def check_status(check: FileCheck, now: datetime) -> str:
    if check.missing:
        return "missing"
    if check.error is not None:
        return "error"
    if check.is_fresh(now):
        return "ok"
    return "stale"


# Функция возраста файла в часах (None, если время изменения неизвестно)
def age_hours(check: FileCheck, now: datetime) -> float | None:
    if check.modified is None:
        return None
    return round((now - check.modified).total_seconds() / 3600, 1)
