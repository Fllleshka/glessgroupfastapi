# Версия приложения = VERSION_BASE (major.minor, меняем руками при крупных изменениях)
# + номер сборки — число коммитов в истории.
# Номер сборки считает deploy/deploy.ps1 на сервере (там полный клон) и пишет в файл VERSION
# в корне приложения; файл в .gitignore. Без файла (локальный запуск, тесты) версия — «<база>.dev».
from pathlib import Path

basedir = Path(__file__).resolve().parent

VERSION_BASE = "2.2"
VERSION_FILE = basedir / "VERSION"


# Номер сборки из файла: целое число без пробелов; нет файла или не число → None
def read_build(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8-sig").strip()
    except OSError:
        return None
    return text if text.isdigit() else None


# «2.2.253» по файлу VERSION; без номера сборки — «2.2.dev»
def app_version(path: Path = VERSION_FILE) -> str:
    return f"{VERSION_BASE}.{read_build(path) or 'dev'}"
