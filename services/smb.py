import logging
import errno
import sys
import time
from datetime import datetime
from pathlib import PureWindowsPath
# Библиотека для получения файла по smb
import smbclient

from smbprotocol.exceptions import SMBOSError
from config import get_settings

SMB_TIMEOUT = 10
READ_ATTEMPTS = 3
READ_DELAY = 3


# Объявление логгера
logger = logging.getLogger(__name__)

class SmbError(Exception):
    """Ошибка чтения файла по SMB"""

class SmbFileNotFoundError(SmbError):
    """Файла по указанному пути нет"""

class SmbUnavailableError(SmbError):
    """Сетевой диск недоступен или не удалось войти"""

# Чтение файла
def read_smb_file(path: str) -> bytes:
    # Импорт настроек
    settings = get_settings()
    # Читаем данные
    for attempt in range(1, READ_ATTEMPTS + 1):
        try:
            with smbclient.open_file(path,
                                mode = "rb",
                                username = settings.smb_user,
                                password = settings.smb_password.get_secret_value(),
                                share_access = "rw",
                                connection_timeout = SMB_TIMEOUT) as file:
                return file.read()
        except SMBOSError as e:
            if e.errno == errno.ENOENT:
                raise SmbFileNotFoundError(f"Файл {path} не найден.") from e
            raise SmbUnavailableError("Сетевой диск недоступен или неверные логин и пароль") from e
        except ValueError as e:
            logger.warning(f"Предупреждение открытия файла {path} попытка {attempt} не удалась")
            if attempt != READ_ATTEMPTS:
                time.sleep(READ_DELAY)
            last_error = e
    raise SmbUnavailableError(f"Файл недоступен, попыток: {READ_ATTEMPTS}") from last_error


# Время изменения файла на файл-сервере (по SMB, под FASTAPISMBUSER)
def smb_file_mtime(path: str) -> datetime:
    settings = get_settings()
    try:
        result = smbclient.stat(path,
                                username = settings.smb_user,
                                password = settings.smb_password.get_secret_value(),
                                connection_timeout = SMB_TIMEOUT)
    except SMBOSError as e:
        if e.errno == errno.ENOENT:
            raise SmbFileNotFoundError(f"Файл {path} не найден.") from e
        raise SmbUnavailableError("Сетевой диск недоступен или неверные логин и пароль") from e
    except ValueError as e:
        raise SmbUnavailableError("Сетевой диск недоступен") from e
    return datetime.fromtimestamp(result.st_mtime)


# Корень сетевой папки: \\192.168.20.215\фото товара\1 → \\192.168.20.215\фото товара; локальный путь → None
def share_root(path: str) -> str | None:
    anchor = PureWindowsPath(path).anchor.rstrip("\\")
    return anchor if anchor.startswith("\\\\") else None


# Подключение сетевой папки средствами Windows (как net use, без буквы диска)
def add_windows_connection(root: str, user: str, password: str) -> None:
    import win32netcon
    import win32wnet

    resource = win32wnet.NETRESOURCE()
    resource.dwType = win32netcon.RESOURCETYPE_DISK
    resource.lpRemoteName = root
    win32wnet.WNetAddConnection2(resource, password, user, 0)


# Подключить сетевую папку под FASTAPISMBUSER, чтобы обычные операции с файлами (pathlib, shutil)
# шли под этой учёткой, а не под учёткой пула IIS. Не на Windows и для локальных путей — ничего не делает.
# Уже подключена под другой учёткой (1219) — оставляем как есть
def connect_windows_share(path: str) -> None:
    root = share_root(path)
    if root is None or sys.platform != "win32":
        return
    settings = get_settings()
    try:
        add_windows_connection(root, settings.smb_user, settings.smb_password.get_secret_value())
    except Exception as e:
        code = getattr(e, "winerror", None)
        if code == 1219:
            return
        reason = getattr(e, "strerror", None) or type(e).__name__
        raise SmbUnavailableError(f"Не удалось подключить {root}: {reason}") from e
