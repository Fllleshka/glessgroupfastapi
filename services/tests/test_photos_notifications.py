from datetime import datetime

from services import notifications
from services.notifications import (photos_message, broken_photo_message, compare_photos_message,
                                    sync_photos_message, sample, plural, POSITIONS, notify_photos)
from services.photos import ParseReport, BrokenPhoto, SlotDiff, SlotSync
from services.notifications import weekly_photos_message, epc_photos_message
from services.epc_photos import EpcPhotosReport
from services.photo_stats import WeekSummary, UnknownOwner

MOMENT = datetime(2026, 12, 11, 14, 0)


def test_sample():
    assert sample(["1", "2"]) == "1, 2"
    assert sample([str(n) for n in range(1, 13)]) == "1, 2, 3, 4, 5 …и ещё 7"


def test_plural():
    assert [plural(n, POSITIONS) for n in (1, 2, 5, 11, 21, 22, 112)] == \
           ["позиция", "позиции", "позиций", "позиций", "позиция", "позиции", "позиций"]


# Итог разбора — вариант Б
def test_photos_message():
    report = ParseReport(processed=[("39430", 5), ("39431", 3), ("40112", 5), ("40115", 2), ("40120", 1),
                                    ("40121", 1)],
                         skipped=[("Новая папка", "имя не номер"), ("40200", "папку меняют прямо сейчас"),
                                  ("40201", "пустая")],
                         trimmed=[("40112", 8)])

    assert photos_message(report, MOMENT) == ("📷 Фото товаров\n"
                                              "✅ Обработано: 6 позиций (17 фото)\n"
                                              "39430, 39431, 40112, 40115, 40120 …и ещё 1\n"
                                              "⏸ Отложено до следующего разбора: 3\n"
                                              "• Новая папка — имя не номер\n"
                                              "• 40200 — папку меняют прямо сейчас\n"
                                              "• 40201 — пустая\n"
                                              "✂️ Взяты первые 5 фото: 40112 (было 8)\n"
                                              "11.12.2026 14:00")


# Ошибка записи — тоже карточка
def test_photos_message_errors_only():
    report = ParseReport(errors=[("39430", "нет доступа")])
    assert photos_message(report, MOMENT) == ("📷 Фото товаров\n"
                                              "❌ Не удалось записать: 1\n"
                                              "• 39430 — нет доступа\n"
                                              "11.12.2026 14:00")


# Ничего не разобрано — сообщения нет, даже если что-то отложено
def test_photos_message_nothing(monkeypatch):
    report = ParseReport(skipped=[("40201", "пустая")])
    assert photos_message(report, MOMENT) is None

    sent = []
    monkeypatch.setattr(notifications, "send_telegram", lambda text, chat_id=None: sent.append(text))
    notify_photos(report)
    assert sent == []


def test_broken_photo_message():
    alert = BrokenPhoto("40210", "IMG_0034.jpg", datetime(2026, 12, 11, 13, 0))
    assert broken_photo_message(alert, MOMENT) == ("🔴 Фото товаров: битое изображение\n"
                                                   "Папка: 40210\n"
                                                   "Файл: IMG_0034.jpg\n"
                                                   "Не открывается с 13:00, разбор отложен.\n"
                                                   "11.12.2026 14:00")


# Напоминание через сутки: время с датой
def test_broken_photo_message_reminder():
    alert = BrokenPhoto("40210", "IMG_0034.jpg", datetime(2026, 12, 10, 13, 0), reminder=True)
    assert broken_photo_message(alert, MOMENT) == ("🔴 Фото товаров: битое изображение (напоминание)\n"
                                                   "Папка: 40210\n"
                                                   "Файл: IMG_0034.jpg\n"
                                                   "Не открывается с 10.12.2026 13:00, разбор отложен.\n"
                                                   "11.12.2026 14:00")


def test_compare_photos_message():
    diffs = [SlotDiff(1, only_main=["39430.jpg", "39431.jpg"], only_site=["37500.jpg"], different=["38001.jpg"]),
             SlotDiff(2),
             SlotDiff(3, only_main=[f"{n}.jpg" for n in range(40200, 40212)]),
             SlotDiff(4),
             SlotDiff(5, wrong_case=[("215", "39430.JPG")])]

    assert compare_photos_message(diffs, "https://gless.group/files/comparephotos.xlsx", MOMENT) == (
        "🔍 Сравнение фото 215 ↔ 35\n"
        "Расхождений: 17 в 3 папках из 5\n"
        "\n"
        "📁 Папка 1\n"
        "➕ Нет на 35 — скопировать с 215 (2):\n"
        "39430, 39431\n"
        "🔄 Фото разные — заменить на 35 фото с 215 (1):\n"
        "38001\n"
        "🗑 Есть только на 35 — удалить с 35 (1):\n"
        "37500\n"
        "\n"
        "📁 Папка 3\n"
        "➕ Нет на 35 — скопировать с 215 (12):\n"
        "40200, 40201, 40202, 40203, 40204 …и ещё 7\n"
        "\n"
        "📁 Папка 5\n"
        "🔠 Имя не в нижнем регистре — переименовать (1):\n"
        "39430.JPG → 39430.jpg (215)\n"
        "\n"
        "✅ Папки 2, 4 совпадают\n"
        "Полный список: https://gless.group/files/comparephotos.xlsx\n"
        "Привести к одному виду: POST /api/v1/comparephotos?sync=true\n"
        "11.12.2026 14:00")


def test_compare_photos_message_same():
    diffs = [SlotDiff(slot) for slot in range(1, 6)]
    assert compare_photos_message(diffs, None, MOMENT) == ("🔍 Сравнение фото 215 ↔ 35\n"
                                                           "✅ 215 и 35 совпадают\n"
                                                           "11.12.2026 14:00")


def test_sync_photos_message():
    results = [SlotSync(1, copied=["39430.jpg"], replaced=["38001.jpg"], deleted=["37500.jpg"]),
               SlotSync(2),
               SlotSync(3, renamed=[("215", "500.JPG")], failed=[("600.JPG", "на 35 есть и 600.JPG, и 600.jpg")]),
               SlotSync(4),
               SlotSync(5)]
    diffs = [SlotDiff(1), SlotDiff(2), SlotDiff(3, wrong_case=[("35", "600.JPG")]), SlotDiff(4), SlotDiff(5)]

    assert sync_photos_message(results, diffs, "comparephotos.xlsx", MOMENT) == (
        "🔄 Синхронизация фото 215 → 35\n"
        "\n"
        "📁 Папка 1\n"
        "➕ Скопировано на 35 (1):\n"
        "39430\n"
        "🔄 Заменено на 35 (1):\n"
        "38001\n"
        "🗑 Удалено с 35 (1):\n"
        "37500\n"
        "\n"
        "📁 Папка 3\n"
        "🔠 Переименовано (1):\n"
        "500.JPG → 500.jpg (215)\n"
        "❌ Не удалось (1):\n"
        "• 600.JPG — на 35 есть и 600.JPG, и 600.jpg\n"
        "\n"
        "⚠️ Осталось расхождений: 1\n"
        "Полный список: comparephotos.xlsx\n"
        "11.12.2026 14:00")


def test_sync_photos_message_nothing():
    results = [SlotSync(slot) for slot in range(1, 6)]
    diffs = [SlotDiff(slot) for slot in range(1, 6)]
    assert sync_photos_message(results, diffs, None, MOMENT) == ("🔄 Синхронизация фото 215 → 35\n"
                                                                 "Менять было нечего\n"
                                                                 "\n"
                                                                 "✅ 215 и 35 совпадают\n"
                                                                 "11.12.2026 14:00")


# ---------- Учёт по сотрудникам ----------

def test_photos_message_with_people():
    report = ParseReport(processed=[("39430", 5), ("40112", 3), ("40115", 5)],
                         skipped=[("Новая папка", "имя не номер")], trimmed=[("39430", 7)])
    owners = {"39430": "Киреев", "40112": "Пушкарь", "40115": "Неопределено"}
    people = [("Киреев В.В.", 5), ("Пушкарь А.А.", 3), ("Неопределено", 5)]

    assert photos_message(report, MOMENT, owners, people) == (
        "📷 Фото товаров\n"
        "✅ Обработано: 3 позиции (13 фото)\n"
        "39430 (Киреев), 40112 (Пушкарь), 40115 (Неопределено)\n"
        "👤 Киреев В.В. — 5 · Пушкарь А.А. — 3 · Неопределено — 5\n"
        "⏸ Отложено до следующего разбора: 1\n"
        "• Новая папка — имя не номер\n"
        "✂️ Взяты первые 5 фото: 39430 (было 7)\n"
        "11.12.2026 14:00")


def test_photos_message_sheets_error():
    report = ParseReport(processed=[("39430", 5)])
    assert photos_message(report, MOMENT, {"39430": "Киреев"}, [("Киреев В.В.", 5)], "ConnectionError") == (
        "📷 Фото товаров\n"
        "✅ Обработано: 1 позиция (5 фото)\n"
        "39430 (Киреев)\n"
        "👤 Киреев В.В. — 5\n"
        "⚠️ Google Sheets не обновлён (ConnectionError), допишу при следующем разборе\n"
        "11.12.2026 14:00")


def test_weekly_photos_message():
    summary = WeekSummary(datetime(2026, 12, 5), datetime(2026, 12, 12),
                          people=[("Киреев В.В.", 35), ("Пушкарь А.А.", 12), ("Чикирев А.А.", 4)],
                          unknown_photos=6, total=57,
                          unknown_owners=[UnknownOwner("GLESS\\ivanov2", 5, ["40112", "40115"]),
                                          UnknownOwner("S-1-5-21-1107", 1, ["39500"])])

    assert weekly_photos_message(summary, "05.12–11.12.2026", datetime(2026, 12, 12, 2, 0)) == (
        "📊 Фото за неделю 05.12–11.12.2026\n"
        "Киреев В.В. — 35\n"
        "Пушкарь А.А. — 12\n"
        "Чикирев А.А. — 4\n"
        "Неопределено — 6\n"
        "Всего: 57 фото\n"
        "\n"
        "❔ Не найден сотрудник:\n"
        "• GLESS\\ivanov2 — 5 фото (40112, 40115)\n"
        "• S-1-5-21-1107 — 1 фото (39500)\n"
        "Добавь SID этих учёток сотрудникам в .env (USER_<КЛЮЧ>_SID)\n"
        "12.12.2026 02:00")


def test_weekly_photos_message_empty():
    summary = WeekSummary(datetime(2026, 12, 5), datetime(2026, 12, 12))
    assert weekly_photos_message(summary, "05.12–11.12.2026", datetime(2026, 12, 12, 2, 0), "SheetsError") == (
        "📊 Фото за неделю 05.12–11.12.2026\n"
        "Фото за неделю не загружались\n"
        "⚠️ Google Sheets не обновлён (SheetsError)\n"
        "12.12.2026 02:00")


# Схемы из каталога Mazda EPC
def test_epc_photos_message():
    report = EpcPhotosReport(created=1200, removed=3, kept=2500, not_found=40, pending=1300, waiting=12,
                             errors=["1: ValueError: плохой TIF", "2: OSError: нет файла", "3: KeyError: 'x'",
                                     "4: ValueError: четвёртая"])

    assert epc_photos_message(report, MOMENT) == ("🗺 Схемы из каталога Mazda EPC\n"
                                                  "Создано: 1 200\n"
                                                  "Удалено: 3\n"
                                                  "Всего с картинками: 3 700\n"
                                                  "Не найдено в каталоге: 40\n"
                                                  "Осталось нарисовать: 1 300\n"
                                                  "Ждут своего фото (новые, < 7 дней): 12\n"
                                                  "❌ Ошибок: 4\n"
                                                  "• 1: ValueError: плохой TIF\n"
                                                  "• 2: OSError: нет файла\n"
                                                  "• 3: KeyError: 'x'\n"
                                                  "…и ещё 1\n"
                                                  "11.12.2026 14:00")


def test_epc_photos_message_clean():
    report = EpcPhotosReport(created=0, kept=2500, not_found=40)

    assert epc_photos_message(report, MOMENT) == ("🗺 Схемы из каталога Mazda EPC\n"
                                                  "Создано: 0\n"
                                                  "Всего с картинками: 2 500\n"
                                                  "Не найдено в каталоге: 40\n"
                                                  "11.12.2026 14:00")
