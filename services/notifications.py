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


# Карточка статистики звонков: текст собирает services.call_stats.card_text
def notify_call_stats(build) -> None:
    notify(build)


def notify_call_stats_error(reason: str) -> None:
    notify(lambda: "\n".join(["❌ Статистика звонков НЕ собрана", f"Причина: {reason}",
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


# ---------- Фото товаров ----------

# Слово по числу: plural(1, ("позиция", "позиции", "позиций")) → «позиция»
def plural(count: int, forms: tuple[str, str, str]) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return forms[0]
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return forms[1]
    return forms[2]


POSITIONS = ("позиция", "позиции", "позиций")
SAMPLE_LIMIT = 5


# Не больше 5 значений через запятую, остальные — «…и ещё N» (сообщение Telegram — до 4096 символов)
def sample(items: list[str], limit: int = SAMPLE_LIMIT) -> str:
    shown = ", ".join(items[:limit])
    rest = len(items) - limit
    return f"{shown} …и ещё {rest}" if rest > 0 else shown


# Строки-пункты: не больше 5, остальные — «…и ещё N»
def bullets(items: list[str], limit: int = SAMPLE_LIMIT) -> list[str]:
    lines = [f"• {item}" for item in items[:limit]]
    if len(items) > limit:
        lines.append(f"…и ещё {len(items) - limit}")
    return lines


# Номер позиции из имени файла: 39430.jpg → 39430; не jpg — имя целиком
def photo_number(name: str) -> str:
    return name[:-4] if name.lower().endswith(".jpg") else name


# Итог разбора фото. None — ничего не разобрано и ошибок записи нет: сообщение не нужно.
# owners — номер → фамилия загрузившего (или «Неопределено»), people — итог по сотрудникам,
# sheets_error — почему не записалось в Google Sheets
def photos_message(report, moment: datetime, owners: dict[str, str] | None = None,
                   people: list[tuple[str, int]] | None = None, sheets_error: str | None = None) -> str | None:
    if not report.processed and not report.errors:
        return None
    lines = ["📷 Фото товаров"]
    if report.processed:
        count = len(report.processed)
        owners = owners or {}
        lines.append(f"✅ Обработано: {count} {plural(count, POSITIONS)} ({report.photos} фото)")
        lines.append(sample([f"{number} ({owners[number]})" if number in owners else number
                             for number, _ in report.processed]))
        if people:
            lines.append("👤 " + " · ".join(f"{name} — {photos}" for name, photos in people))
    if report.skipped:
        lines.append(f"⏸ Отложено до следующего разбора: {len(report.skipped)}")
        lines += bullets([f"{name} — {reason}" for name, reason in report.skipped])
    if report.trimmed:
        lines.append("✂️ Взяты первые 5 фото: " + sample([f"{number} (было {total})"
                                                          for number, total in report.trimmed]))
    if report.errors:
        lines.append(f"❌ Не удалось записать: {len(report.errors)}")
        lines += bullets([f"{number} — {reason}" for number, reason in report.errors])
    if sheets_error:
        lines.append(f"⚠️ Google Sheets не обновлён ({sheets_error}), допишу при следующем разборе")
    lines.append(format_time(moment))
    return "\n".join(lines)


# Недельная сводка загрузки фото: по сотрудникам, «Неопределено», всего; ненайденные учётки.
# summary — services.photo_stats.WeekSummary, label — «05.12–11.12.2026»
def weekly_photos_message(summary, label: str, moment: datetime, sheets_error: str | None = None) -> str:
    lines = [f"📊 Фото за неделю {label}"]
    if not summary.total:
        lines.append("Фото за неделю не загружались")
    else:
        lines += [f"{name} — {photos}" for name, photos in summary.people]
        if summary.unknown_photos:
            lines.append(f"Неопределено — {summary.unknown_photos}")
        lines.append(f"Всего: {format_count(summary.total)} фото")
    if summary.unknown_owners:
        lines += ["", "❔ Не найден сотрудник:"]
        lines += bullets([f"{owner.owner} — {owner.photos} фото ({sample(owner.numbers)})"
                          for owner in summary.unknown_owners])
        lines.append("Добавь SID этих учёток сотрудникам в .env (USER_<КЛЮЧ>_SID)")
    if sheets_error:
        lines.append(f"⚠️ Google Sheets не обновлён ({sheets_error})")
    lines.append(format_time(moment))
    return "\n".join(lines)


# С какого времени фото битое: сегодня — только время, раньше — с датой
def since_time(since: datetime, moment: datetime) -> str:
    return since.strftime("%H:%M") if since.date() == moment.date() else format_time(since)


# Карточка о битом фото (второй разбор подряд или напоминание через сутки)
def broken_photo_message(alert, moment: datetime) -> str:
    header = "🔴 Фото товаров: битое изображение"
    if alert.reminder:
        header += " (напоминание)"
    return "\n".join([header, f"Папка: {alert.number}", f"Файл: {alert.file}",
                      f"Не открывается с {since_time(alert.since, moment)}, разбор отложен.",
                      format_time(moment)])


# Группы расхождений в карточке сравнения: поле SlotDiff и что с ним сделать
COMPARE_GROUPS = [("only_main", "➕ Нет на 35 — скопировать с 215"),
                  ("different", "🔄 Фото разные — заменить на 35 фото с 215"),
                  ("only_site", "🗑 Есть только на 35 — удалить с 35"),
                  ("wrong_case", "🔠 Имя не в нижнем регистре — переименовать")]


def group_values(attr: str, names: list[str]) -> list[str]:
    if attr == "wrong_case":
        return [f"{name} → {name.lower()} ({machine})" for machine, name in names]
    return [photo_number(name) for name in names]


# Строка про совпавшие папки: «✅ Папка 2 совпадает» / «✅ Папки 2, 4 совпадают»
def same_slots_line(slots: list[int]) -> str:
    numbers = ", ".join(str(slot) for slot in slots)
    return f"✅ Папка {numbers} совпадает" if len(slots) == 1 else f"✅ Папки {numbers} совпадают"


# Карточка сравнения 215 ↔ 35: по каждой папке — номера и что сделает синхронизация
def compare_photos_message(diffs: list, report_link: str | None, moment: datetime) -> str:
    lines = ["🔍 Сравнение фото 215 ↔ 35"]
    bad = [diff for diff in diffs if diff.total]
    if not bad:
        return "\n".join([*lines, "✅ 215 и 35 совпадают", format_time(moment)])
    total = sum(diff.total for diff in bad)
    folders = "папке" if len(bad) == 1 else "папках"
    lines.append(f"Расхождений: {total} в {len(bad)} {folders} из {len(diffs)}")
    for diff in bad:
        lines += ["", f"📁 Папка {diff.slot}"]
        for attr, title in COMPARE_GROUPS:
            names = getattr(diff, attr)
            if names:
                lines += [f"{title} ({len(names)}):", sample(group_values(attr, names))]
    same = [diff.slot for diff in diffs if not diff.total]
    if same:
        lines += ["", same_slots_line(same)]
    if report_link:
        lines.append(f"Полный список: {report_link}")
    lines.append("Привести к одному виду: POST /api/v1/comparephotos?sync=true")
    lines.append(format_time(moment))
    return "\n".join(lines)


# Карточка синхронизации 215 → 35: что сделано по каждой папке и осталось ли расхождение
def sync_photos_message(results: list, diffs_after: list, report_link: str | None, moment: datetime) -> str:
    lines = ["🔄 Синхронизация фото 215 → 35"]
    for result in results:
        if not result.total and not result.failed:
            continue
        lines += ["", f"📁 Папка {result.slot}"]
        groups = [("➕ Скопировано на 35", [photo_number(n) for n in result.copied]),
                  ("🔄 Заменено на 35", [photo_number(n) for n in result.replaced]),
                  ("🗑 Удалено с 35", [photo_number(n) for n in result.deleted]),
                  ("🔠 Переименовано", [f"{n} → {n.lower()} ({machine})" for machine, n in result.renamed])]
        for title, values in groups:
            if values:
                lines += [f"{title} ({len(values)}):", sample(values)]
        if result.failed:
            lines.append(f"❌ Не удалось ({len(result.failed)}):")
            lines += bullets([f"{name} — {reason}" for name, reason in result.failed])
    if len(lines) == 1:
        lines.append("Менять было нечего")
    remaining = sum(diff.total for diff in diffs_after)
    lines.append("")
    if remaining:
        lines.append(f"⚠️ Осталось расхождений: {remaining}")
        if report_link:
            lines.append(f"Полный список: {report_link}")
    else:
        lines.append("✅ 215 и 35 совпадают")
    lines.append(format_time(moment))
    return "\n".join(lines)


# Ссылка на отчёт сравнения в папке прайс-листов; без PRICELISTSURL — просто имя файла
def photos_report_link(file_name: str) -> str:
    base_url = get_settings().pricelists_url
    return f"{base_url.rstrip('/')}/{file_name}" if base_url else file_name


def notify_photos(report, owners: dict[str, str] | None = None, people: list[tuple[str, int]] | None = None,
                  sheets_error: str | None = None) -> None:
    if report.processed or report.errors:
        notify(lambda: photos_message(report, datetime.now(), owners, people, sheets_error))


def notify_weekly_photos(summary, label: str, sheets_error: str | None = None) -> None:
    notify(lambda: weekly_photos_message(summary, label, datetime.now(), sheets_error))


def notify_broken_photo(alert) -> None:
    notify(lambda: broken_photo_message(alert, datetime.now()))


def notify_photos_compare(diffs: list, report_link: str | None) -> None:
    notify(lambda: compare_photos_message(diffs, report_link, datetime.now()))


def notify_photos_sync(results: list, diffs_after: list, report_link: str | None) -> None:
    notify(lambda: sync_photos_message(results, diffs_after, report_link, datetime.now()))


def notify_photos_error(header: str, reason: str) -> None:
    notify(lambda: "\n".join([f"❌ {header}", f"Причина: {reason}", format_time(datetime.now())]))


# ---------- Схемы из каталога Mazda EPC ----------

EPC_ERRORS_SHOWN = 3


# Ежедневный отчёт: сколько позиций получили схемы из каталога. report — services.epc_photos.EpcPhotosReport
def epc_photos_message(report, moment: datetime) -> str:
    lines = ["🗺 Схемы из каталога Mazda EPC", f"Создано: {format_count(report.created)}"]
    if report.removed:
        lines.append(f"Удалено: {format_count(report.removed)}")
    lines.append(f"Всего с картинками: {format_count(report.total)}")
    lines.append(f"Не найдено в каталоге: {format_count(report.not_found)}")
    if report.pending:
        lines.append(f"Осталось нарисовать: {format_count(report.pending)}")
    if report.waiting:
        lines.append(f"Ждут своего фото (новые, < 7 дней): {format_count(report.waiting)}")
    if report.errors:
        lines.append(f"❌ Ошибок: {len(report.errors)}")
        lines += bullets(report.errors, EPC_ERRORS_SHOWN)
    lines.append(format_time(moment))
    return "\n".join(lines)


def notify_epc_photos(report) -> None:
    notify(lambda: epc_photos_message(report, datetime.now()))


def notify_epc_photos_error(reason: str) -> None:
    notify(lambda: "\n".join(["❌ Схемы из каталога Mazda EPC: не выполнено", f"Причина: {reason}",
                              format_time(datetime.now())]))


# ---------- Ночная проверка файлов ----------

# Строка необновлённого файла: когда изменён и сколько часов назад, «файла нет» или почему недоступен
def stale_file_line(check, moment: datetime) -> str:
    if check.missing:
        return f"• {check.title} — файла нет"
    if check.error:
        word = "недоступна" if check.title.startswith("Выгрузка") else "недоступен"
        return f"• {check.title} — {word}: {check.error}"
    hours = int((moment - check.modified).total_seconds() // 3600)
    return f"• {check.title} — изменён {format_time(check.modified)} ({hours} ч назад)"


# Карточка ночной проверки: только необновлённые файлы
def freshness_message(stale: list, total: int, moment: datetime) -> str:
    lines = ["⚠️ Ночная проверка: файлы не обновились"]
    lines += [stale_file_line(check, moment) for check in stale]
    lines.append(f"Не обновилось: {len(stale)} из {total}")
    lines.append(format_time(moment))
    return "\n".join(lines)


def notify_freshness(stale: list, total: int, moment: datetime) -> None:
    notify(lambda: freshness_message(stale, total, moment))


# ---------- Вход на дашборд ----------

# Карточка о блокировке учётной записи после неудачных попыток. Пароль сюда не попадает
def login_locked_message(login: str, moment: datetime) -> str:
    return "\n".join(["🔒 Дашборд: вход заблокирован", f"Логин: {login}",
                      "Слишком много неверных паролей подряд, блокировка на 15 минут.", format_time(moment)])


def notify_login_locked(login: str) -> None:
    notify(lambda: login_locked_message(login, datetime.now()))
