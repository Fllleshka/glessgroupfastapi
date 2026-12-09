import logging
from datetime import date, datetime
from pathlib import PureWindowsPath

from config import get_settings
from services.telegram import send_telegram

logger = logging.getLogger(__name__)


# Число с пробелами между разрядами: 12383 → «12 383»
def format_count(value: int) -> str:
    return f"{value:,}".replace(",", " ")


# Время в уведомлении (по часам сервера — омское)
def format_time(moment: datetime) -> str:
    return moment.strftime("%d.%m.%Y %H:%M")


# Строка с именами файлов
def files_line(files: list[str]) -> str:
    title = "Файл" if len(files) == 1 else "Файлы"
    return f"{title}: {', '.join(files)}"


# Сообщение об успешном прайс-листе: заголовок, файлы, цифры, ссылки, время
def pricelist_message(header: str, files: list[str], lines: list[str],
                      base_url: str | None, moment: datetime) -> str:
    parts = [f"✅ {header}", files_line(files), *lines]
    if base_url:
        parts += [f"{base_url.rstrip('/')}/{name}" for name in files]
    parts.append(format_time(moment))
    return "\n".join(parts)


# Сообщение об ошибке
def error_message(header: str, files: list[str], reason: str, moment: datetime, icon: str = "❌") -> str:
    return "\n".join([f"{icon} {header}", files_line(files), f"Причина: {reason}", format_time(moment)])


# Сообщение об успешной загрузке выгрузки 1С в базу
def products_message(file_name: str, created: int, updated: int, unchanged: int, lost: int,
                     moment: datetime) -> str:
    counts = (f"Создано: {format_count(created)} · Изменено: {format_count(updated)} · "
              f"Без изменений: {format_count(unchanged)} · Пропало: {format_count(lost)}")
    return "\n".join(["✅ Выгрузка 1С загружена в базу", files_line([file_name]), counts, format_time(moment)])


# Строка одного менеджера call-центра
def manager_line(name: str, shortnumber: int, status: str, ok: bool) -> str:
    action = {"ONLINE": "включить", "OFFLINE": "выключить"}.get(status, status)
    if not ok:
        return f"❌ {name} ({shortnumber}) — не удалось {action}"
    if status == "ONLINE":
        return f"🟢 {name} ({shortnumber}) — включён"
    if status == "OFFLINE":
        return f"⚪ {name} ({shortnumber}) — выключен"
    return f"{name} ({shortnumber}) — {status}"


# Сообщение об активации менеджеров: по строке на менеджера, итог, время.
# results — объекты с полями name, shortnumber, status, ok
def callcenter_message(day: date, results: list, not_in_schedule: list[str], moment: datetime) -> str:
    errors = sum(1 for r in results if not r.ok)
    enabled = sum(1 for r in results if r.ok and r.status == "ONLINE")
    disabled = sum(1 for r in results if r.ok and r.status == "OFFLINE")
    header = f"Call-центр на {day.strftime('%d.%m.%Y')}"
    header = f"⚠️ {header}: есть ошибки" if errors else f"✅ {header}"
    lines = [manager_line(r.name, r.shortnumber, r.status, r.ok) for r in results]
    lines += [f"❔ {name} — нет в графике" for name in not_in_schedule]
    summary = f"Включено: {enabled} · Выключено: {disabled} · Нет в графике: {len(not_in_schedule)}"
    if errors:
        summary += f" · Ошибок: {errors}"
    return "\n".join([header, *lines, summary, format_time(moment)])


# Площадки балансов: название и что пополнять
BALANCE_PLATFORMS = {
    "avito": ("Авито", "аванс"),
    "drom": ("Дром", "баланс"),
    "yandex_direct": ("Яндекс Директ", "общий счёт"),
}


# Слово «день» в нужной форме: 1 день, 2 дня, 5 дней
def days_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "день"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return "дня"
    return "дней"


# Сумма в рублях со знаком: «+1 200 ₽», «−1 400 ₽»
def format_change(value) -> str:
    sign = "+" if value > 0 else "−" if value < 0 else ""
    return f"{sign}{format_count(round(abs(value)))} ₽"


# Карточка баланса. forecast — объект с полями amount, daily_spend, days_left, day_change, status
def balance_message(platform: str, forecast, moment: datetime) -> str:
    title, what = BALANCE_PLATFORMS[platform]
    headers = {"ok": f"🟢 {title}: баланс в порядке",
               "low": f"🔴 {title}: пора пополнить {what}",
               "unknown": f"⚪ {title}: прогноз появится позже"}
    lines = [headers[forecast.status], f"Баланс: {format_count(round(forecast.amount))} ₽"]
    if forecast.days_left is not None:
        lines.append(f"Хватит на: ~{forecast.days_left} {days_word(forecast.days_left)}")
    if forecast.daily_spend is not None:
        lines.append(f"Средний расход: {format_count(round(forecast.daily_spend))} ₽/день (за 7 дней)")
    if forecast.day_change is not None:
        lines.append(f"За сутки: {format_change(forecast.day_change)}")
    lines.append(format_time(moment))
    return "\n".join(lines)


# Имя файла выгрузки 1С из настроек (путь может быть сетевым, с обратными слэшами)
def products_file_name() -> str:
    return PureWindowsPath(get_settings().products_file).name


# Отправка: уведомление не должно ломать ручку, поэтому все ошибки только в лог
def notify(build) -> None:
    try:
        text = build()
    except Exception as e:
        logger.warning(f"Не удалось подготовить уведомление: {type(e).__name__}")
        return
    send_telegram(text)


def notify_pricelist(header: str, files: list[str], lines: list[str]) -> None:
    notify(lambda: pricelist_message(header, files, lines, get_settings().pricelists_url, datetime.now()))


def notify_pricelist_error(header: str, files: list[str], reason: str) -> None:
    notify(lambda: error_message(header, files, reason, datetime.now()))


def notify_products(created: int, updated: int, unchanged: int, lost: int) -> None:
    notify(lambda: products_message(products_file_name(), created, updated, unchanged, lost, datetime.now()))


def notify_products_error(header: str, reason: str, icon: str = "❌") -> None:
    notify(lambda: error_message(header, [products_file_name()], reason, datetime.now(), icon))


def notify_callcenter(day: date, results: list, not_in_schedule: list[str]) -> None:
    notify(lambda: callcenter_message(day, results, not_in_schedule, datetime.now()))


def notify_callcenter_error(reason: str) -> None:
    notify(lambda: "\n".join(["❌ Активация менеджеров НЕ выполнена", f"Причина: {reason}",
                                format_time(datetime.now())]))


# Отправка нескольким получателям: администратору (ADMINTELEGRAMID) и дополнительным
def notify_many(build, recipients: list[int]) -> None:
    try:
        text = build()
    except Exception as e:
        logger.warning(f"Не удалось подготовить уведомление: {type(e).__name__}")
        return
    send_telegram(text)
    for chat_id in recipients:
        send_telegram(text, chat_id)


def notify_balance(platform: str, forecast, recipients: list[int]) -> None:
    notify_many(lambda: balance_message(platform, forecast, datetime.now()), recipients)


def notify_balance_error(platform: str, reason: str, recipients: list[int]) -> None:
    title = BALANCE_PLATFORMS[platform][0]
    notify_many(lambda: "\n".join([f"❌ {title}: не удалось получить баланс", f"Причина: {reason}",
                                     format_time(datetime.now())]), recipients)
