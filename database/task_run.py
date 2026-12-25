# Запись запусков задач по расписанию на дашборд — общий механизм для всех ручек
# Библиотека для логирования
import logging
from datetime import datetime

from fastapi import HTTPException

# Импортируем модуль целиком, чтобы тесты могли подменить dashboard_db.log_run
from database import dashboard_db

# Объявление логгера
logger = logging.getLogger(__name__)

# Наибольшая длина текста непредвиденной ошибки на дашборде (вместе с «…»)
MAX_ERROR_LENGTH = 300


# Функция сокращения текста ошибки: только первая строка и не длиннее MAX_ERROR_LENGTH
def _shorten(message: str) -> str:
    lines = message.splitlines()
    first = lines[0] if lines else ""
    if len(lines) <= 1 and len(first) <= MAX_ERROR_LENGTH:
        return first
    return first[:MAX_ERROR_LENGTH - 1] + "…"


# Класс записи запуска задачи по расписанию в базу дашборда
class TaskRun:
    # Функция запоминает задачу и время начала запуска
    def __init__(self, task_name: str, schedule_time: str):
        self.task_name = task_name
        self.schedule_time = schedule_time
        self.started = datetime.now().isoformat()
        self._recorded = False

    # Функция записи результата запуска; повторная запись игнорируется (остаётся первая)
    def record(self, status: str, details: str | None = None, error_message: str | None = None) -> None:
        if self._recorded:
            logger.warning(f"Запуск задачи «{self.task_name}» уже записан, повторная запись «{status}» пропущена")
            return
        self._recorded = True
        dashboard_db.log_run(self.task_name, self.schedule_time, self.started, status,
                             details=details, error_message=error_message)

    # Функция записи успешного запуска
    def ok(self, details: str | None = None) -> None:
        self.record("ok", details=details)

    # Функция записи неудачного запуска
    def error(self, error_message: str, details: str | None = None) -> None:
        self.record("error", details=details, error_message=error_message)

    # Функция входа в блок with
    def __enter__(self) -> "TaskRun":
        return self

    # Функция выхода из блока with: непредвиденное исключение записывается и летит дальше
    def __exit__(self, exc_type, exc, traceback) -> bool:
        if self._recorded:
            return False
        if exc is None:
            # Молча «ok» не ставим: забытый вызов ok() — это ошибка, её должны поймать тесты
            logger.warning(f"Задача «{self.task_name}» завершилась без записи результата")
        elif isinstance(exc, HTTPException):
            self.error(_shorten(str(exc.detail)))
        else:
            self.error(_shorten(f"{type(exc).__name__}: {exc}"))
        return False
