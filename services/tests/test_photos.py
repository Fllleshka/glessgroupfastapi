import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from openpyxl import load_workbook
from PIL import Image

from services import photos
from services.photos import (convert_image, process_inbox, update_broken_state, load_state, save_state,
                             compare_slot, compare_photos, sync_photos, write_compare_excel,
                             PhotoFolderError, INBOX_NAME, SlotDiff, BrokenPhoto)

NOW = datetime(2026, 12, 11, 14, 0)
# Время изменения «час назад»: такие папки уже можно разбирать
OLD = (NOW - timedelta(hours=1)).timestamp()

RED, GREEN, BLUE, WHITE, BLACK, GRAY, YELLOW = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255),
                                                (0, 0, 0), (128, 128, 128), (255, 255, 0))


def make_jpeg(path: Path, size=(4000, 3000), color=RED) -> Path:
    Image.new("RGB", size, color).save(path, format="JPEG")
    return path


# Папка с фото от кладовщика; mtime — когда её меняли последний раз
def make_inbox_folder(main: Path, name: str, files: dict[str, tuple], mtime: float = OLD) -> Path:
    folder = main / INBOX_NAME / name
    folder.mkdir()
    for file_name, color in files.items():
        make_jpeg(folder / file_name, color=color)
        os.utime(folder / file_name, (mtime, mtime))
    os.utime(folder, (mtime, mtime))
    return folder


# 215: папки 1–5 и папка для разбора; 35: папки 1–5
@pytest.fixture
def roots(tmp_path):
    main, site = tmp_path / "215", tmp_path / "35"
    for root in (main, site):
        for slot in range(1, 6):
            (root / str(slot)).mkdir(parents=True)
    (main / INBOX_NAME).mkdir()
    return main, site


def pixel(path: Path) -> tuple:
    with Image.open(path) as image:
        return image.convert("RGB").getpixel((10, 10))


def close(color_a: tuple, color_b: tuple) -> bool:
    return all(abs(a - b) <= 8 for a, b in zip(color_a, color_b))


# ---------- Подготовка фото ----------

# 4:3 → вписали в 1920×1440 и обрезали высоту до 1080
def test_convert_image_landscape(tmp_path):
    image = convert_image(make_jpeg(tmp_path / "a.jpg", size=(4000, 3000)))
    assert image.size == (1920, 1080)


# Вертикальное фото → 1080×1440, обрезка по центру до 1080×1080
def test_convert_image_portrait(tmp_path):
    image = convert_image(make_jpeg(tmp_path / "a.jpg", size=(3000, 4000)))
    assert image.size == (1080, 1080)


# Маленькое фото не увеличиваем
def test_convert_image_small(tmp_path):
    image = convert_image(make_jpeg(tmp_path / "a.jpg", size=(800, 600)))
    assert image.size == (800, 600)


# PNG с прозрачностью сохраняется как обычный RGB
def test_convert_image_png_rgba(tmp_path):
    path = tmp_path / "a.png"
    Image.new("RGBA", (400, 300), (255, 0, 0, 128)).save(path)
    assert convert_image(path).mode == "RGB"


# ---------- Разбор ----------

# 7 фото: берём первые 5 по имени, пишем <номер>.jpg на 215 и на 35, исходную папку удаляем
def test_process_inbox_takes_first_five(roots):
    main, site = roots
    folder = make_inbox_folder(main, "39430", {"IMG_7.jpg": GRAY, "IMG_1.JPG": RED, "img_2.jpg": GREEN,
                                               "IMG_3.jpg": BLUE, "IMG_4.jpg": WHITE, "IMG_5.jpg": BLACK,
                                               "IMG_6.jpg": YELLOW})

    report, state = process_inbox(main, site, {}, NOW)

    assert report.processed == [("39430", 5)]
    assert report.photos == 5
    assert report.trimmed == [("39430", 7)]
    assert report.skipped == []
    assert not folder.exists()
    expected = {1: RED, 2: GREEN, 3: BLUE, 4: WHITE, 5: BLACK}
    for root in (main, site):
        for slot, color in expected.items():
            assert os.listdir(root / str(slot)) == ["39430.jpg"]
            assert close(pixel(root / str(slot) / "39430.jpg"), color)
    assert state == {}


# Thumbs.db не считается фото
def test_process_inbox_ignores_thumbs(roots):
    main, site = roots
    folder = make_inbox_folder(main, "100", {"a.jpg": RED})
    (folder / "Thumbs.db").write_bytes(b"\x00\x01")
    os.utime(folder, (OLD, OLD))

    report, _ = process_inbox(main, site, {}, NOW)

    assert report.processed == [("100", 1)]
    assert report.trimmed == []


# Имя не номер, пустая, меняли меньше 10 минут назад — откладываем, папки не трогаем
def test_process_inbox_skips(roots):
    main, site = roots
    make_inbox_folder(main, "Новая папка", {"a.jpg": RED})
    empty = make_inbox_folder(main, "40201", {})
    make_inbox_folder(main, "40200", {"a.jpg": RED}, mtime=(NOW - timedelta(minutes=3)).timestamp())
    os.utime(empty, (OLD, OLD))

    report, _ = process_inbox(main, site, {}, NOW)

    assert report.processed == []
    assert report.skipped == [("40200", "папку меняют прямо сейчас"),
                              ("40201", "пустая"),
                              ("Новая папка", "имя не номер")]
    assert sorted(os.listdir(main / INBOX_NAME)) == ["40200", "40201", "Новая папка"]
    assert os.listdir(main / "1") == []


# Фото с тем же номером в другом регистре (39430.JPG) заменяется на 39430.jpg
def test_process_inbox_replaces_upper_case(roots):
    main, site = roots
    make_jpeg(main / "1" / "39430.JPG", color=BLUE)
    make_inbox_folder(main, "39430", {"a.jpg": RED})

    process_inbox(main, site, {}, NOW)

    assert os.listdir(main / "1") == ["39430.jpg"]
    assert close(pixel(main / "1" / "39430.jpg"), RED)


# Заменяем только по номерам: 2 новых фото, старое фото в папке 4 и чужие номера остаются
def test_process_inbox_keeps_other_files(roots):
    main, site = roots
    make_jpeg(main / "4" / "39430.jpg", color=BLUE)
    make_jpeg(main / "1" / "500.jpg", color=BLUE)
    make_inbox_folder(main, "39430", {"a.jpg": RED, "b.jpg": GREEN})

    process_inbox(main, site, {}, NOW)

    assert sorted(os.listdir(main / "1")) == ["39430.jpg", "500.jpg"]
    assert close(pixel(main / "4" / "39430.jpg"), BLUE)
    assert os.listdir(site / "4") == []


# Битое фото: папку не трогаем, ничего не пишем, запоминаем
def test_process_inbox_broken_first_time(roots):
    main, site = roots
    folder = make_inbox_folder(main, "40210", {"a.jpg": RED})
    (folder / "b.jpg").write_bytes(b"not a picture")
    os.utime(folder / "b.jpg", (OLD, OLD))
    os.utime(folder, (OLD, OLD))

    report, state = process_inbox(main, site, {}, NOW)

    assert report.processed == []
    assert report.skipped == [("40210", "битое фото b.jpg")]
    assert report.broken == []
    assert folder.exists()
    assert os.listdir(main / "1") == []
    assert state == {"40210": {"since": NOW.isoformat(), "notified": None, "reminded": False}}


# Второй разбор подряд — уведомление
def test_process_inbox_broken_second_time(roots):
    main, site = roots
    folder = make_inbox_folder(main, "40210", {})
    (folder / "b.jpg").write_bytes(b"not a picture")
    os.utime(folder / "b.jpg", (OLD, OLD))
    os.utime(folder, (OLD, OLD))
    first = NOW - timedelta(hours=1)
    state = {"40210": {"since": first.isoformat(), "notified": None, "reminded": False}}

    report, state = process_inbox(main, site, state, NOW)

    assert report.broken == [BrokenPhoto("40210", "b.jpg", first)]
    assert state["40210"]["notified"] == NOW.isoformat()


# Напоминание — одно, через сутки после уведомления
def test_update_broken_state_reminder():
    since = NOW - timedelta(hours=30)
    state = {"7": {"since": since.isoformat(), "notified": (NOW - timedelta(hours=5)).isoformat(),
                   "reminded": False}}

    state, alerts = update_broken_state(state, {"7": "a.jpg"}, set(), NOW)
    assert alerts == []

    state, alerts = update_broken_state(state, {"7": "a.jpg"}, set(), NOW + timedelta(hours=19))
    assert alerts == [BrokenPhoto("7", "a.jpg", since, reminder=True)]

    state, alerts = update_broken_state(state, {"7": "a.jpg"}, set(), NOW + timedelta(hours=50))
    assert alerts == []
    assert state["7"]["reminded"] is True


# Починили или удалили папку — запись пропадает; папку меняют прямо сейчас — запись сохраняется
def test_update_broken_state_cleanup():
    entry = {"since": NOW.isoformat(), "notified": None, "reminded": False}
    state, alerts = update_broken_state({"7": entry, "8": entry}, {}, {"8"}, NOW)
    assert state == {"8": entry}
    assert alerts == []


# Нет папки для разбора или папок 1–5 — ошибка
def test_process_inbox_no_inbox(roots):
    main, site = roots
    (main / INBOX_NAME).rmdir()
    with pytest.raises(PhotoFolderError):
        process_inbox(main, site, {}, NOW)


def test_process_inbox_no_slot_on_site(roots):
    main, site = roots
    (site / "5").rmdir()
    with pytest.raises(PhotoFolderError, match="нет папок: 5"):
        process_inbox(main, site, {}, NOW)


# Состояние в json: запись и чтение; испорченный файл — пустое состояние
def test_state_roundtrip(tmp_path):
    path = tmp_path / "photos_state.json"
    assert load_state(path) == {}
    save_state(path, {"broken": {"7": {"since": "x"}}, "error": False})
    assert load_state(path) == {"broken": {"7": {"since": "x"}}, "error": False}
    path.write_text("{oops", encoding="utf-8")
    assert load_state(path) == {}


# ---------- Сравнение и синхронизация ----------

def fill_compare(main: Path, site: Path) -> None:
    make_jpeg(main / "1" / "100.jpg")                         # только на 215
    make_jpeg(site / "1" / "200.jpg")                         # только на 35
    make_jpeg(main / "1" / "300.jpg", color=RED)              # одинаковые
    make_jpeg(site / "1" / "300.jpg", color=RED)
    make_jpeg(main / "1" / "400.jpg", size=(800, 600))        # разные
    make_jpeg(site / "1" / "400.jpg", size=(400, 300))
    make_jpeg(main / "3" / "500.JPG", color=GREEN)            # регистр
    make_jpeg(site / "3" / "500.jpg", color=GREEN)


def test_compare_slot(roots):
    main, site = roots
    fill_compare(main, site)

    diff = compare_slot(main, site, 1)

    assert diff == SlotDiff(1, only_main=["100.jpg"], only_site=["200.jpg"], different=["400.jpg"])
    assert diff.total == 3
    assert compare_slot(main, site, 3) == SlotDiff(3, wrong_case=[("215", "500.JPG")])


# Неправильное имя на обеих машинах — два расхождения, как два переименования при синхронизации
def test_compare_slot_wrong_case_both(roots):
    main, site = roots
    make_jpeg(main / "5" / "700.JPG", color=GREEN)
    make_jpeg(site / "5" / "700.JPG", color=GREEN)

    diff = compare_slot(main, site, 5)

    assert diff.wrong_case == [("215", "700.JPG"), ("35", "700.JPG")]
    assert diff.total == 2
    results = sync_photos(main, site)
    assert results[4].renamed == [("215", "700.JPG"), ("35", "700.JPG")]


# Папки на 35 нет — всё «только на 215»; нет папки на 215 — ошибка, а не «удалить всё с 35»
def test_compare_photos_folders(roots):
    main, site = roots
    make_jpeg(main / "2" / "100.jpg")
    (site / "2").rmdir()
    diffs = compare_photos(main, site)
    assert diffs[1].only_main == ["100.jpg"]

    (main / "4").rmdir()
    with pytest.raises(PhotoFolderError, match="нет папок: 4"):
        compare_photos(main, site)


def test_sync_photos(roots):
    main, site = roots
    fill_compare(main, site)

    results = sync_photos(main, site)

    assert results[0].copied == ["100.jpg"]
    assert results[0].replaced == ["400.jpg"]
    assert results[0].deleted == ["200.jpg"]
    assert results[2].renamed == [("215", "500.JPG")]
    assert all(result.failed == [] for result in results)
    assert sorted(os.listdir(site / "1")) == ["100.jpg", "300.jpg", "400.jpg"]
    assert os.listdir(main / "3") == ["500.jpg"]
    assert (site / "1" / "400.jpg").stat().st_size == (main / "1" / "400.jpg").stat().st_size
    assert sum(diff.total for diff in compare_photos(main, site)) == 0


# Различает ли файловая система регистр имён (Linux — да, Windows и macOS — нет)
def case_sensitive(folder: Path) -> bool:
    (folder / "case.tmp").write_bytes(b"")
    result = not (folder / "CASE.TMP").exists()
    (folder / "case.tmp").unlink()
    return result


# Оба варианта имени в одной папке (так бывает только на Linux) — не трогаем, сообщаем
def test_sync_photos_case_conflict(roots):
    main, site = roots
    if not case_sensitive(site):
        pytest.skip("файловая система не различает регистр: два таких файла не создать")
    make_jpeg(site / "2" / "600.JPG", color=RED)
    make_jpeg(site / "2" / "600.jpg", color=GREEN)
    make_jpeg(main / "2" / "600.jpg", color=GREEN)

    results = sync_photos(main, site)

    assert results[1].failed == [("600.JPG", "на 35 есть и 600.JPG, и 600.jpg")]


def test_write_compare_excel(roots, tmp_path):
    main, site = roots
    fill_compare(main, site)
    path = tmp_path / "comparephotos.xlsx"

    write_compare_excel(compare_photos(main, site), path)

    rows = list(load_workbook(path).active.iter_rows(values_only=True))
    assert rows == [("Папка", "Номер", "Файл", "Что не так", "Что сделать"),
                    (1, "100", "100.jpg", "Нет на 35", "Скопировать с 215 на 35"),
                    (1, "400", "400.jpg", "Фото разные", "Заменить на 35 фото с 215"),
                    (1, "200", "200.jpg", "Есть только на 35", "Удалить с 35"),
                    (3, "500", "500.JPG", "Имя не в нижнем регистре на 215", "Переименовать в 500.jpg")]


# ---------- Доступ к папкам ----------

# Ошибка доступа при проверке папки (WinError 1326) — PhotoFolderError, а не 500
def test_folder_exists_access_error():
    class Denied:
        def is_dir(self):
            raise OSError(1326, "Неверное имя пользователя или пароль")

        def __str__(self):
            return "\\\\192.168.20.215\\фото товара"

    with pytest.raises(PhotoFolderError, match="Нет доступа к папке .*: Неверное имя пользователя или пароль"):
        photos.folder_exists(Denied())


# Ошибка подключения сетевой папки → PhotoFolderError
def test_connect_folders_error(monkeypatch):
    def broken(path):
        raise photos.SmbError("Не удалось подключить \\\\215\\фото: нет доступа")

    monkeypatch.setattr(photos, "connect_windows_share", broken)
    with pytest.raises(PhotoFolderError, match="Не удалось подключить"):
        photos.connect_folders(Path("a"), Path("b"))


def test_connect_folders(monkeypatch):
    calls = []
    monkeypatch.setattr(photos, "connect_windows_share", calls.append)
    photos.connect_folders(Path("\\\\215\\фото"), Path("\\\\35\\site"))
    assert calls == [str(Path("\\\\215\\фото")), str(Path("\\\\35\\site"))]


# ---------- Кто загрузил ----------

# Владелец — по первому разобранному фото; узнаём до удаления папки
def test_process_inbox_owner(roots):
    main, site = roots
    make_inbox_folder(main, "39430", {"b.jpg": RED, "a.jpg": GREEN})
    asked = []

    def owner_of(path):
        asked.append((path.name, path.exists()))
        return "S-1-5-21-1-1107", "GLESS\\kireev"

    report, _ = process_inbox(main, site, {}, NOW, owner_of=owner_of)

    assert asked == [("a.jpg", True)]
    assert report.uploads == [photos.Upload("39430", 2, "S-1-5-21-1-1107", "GLESS\\kireev")]


# Не на Windows владельца не узнать
def test_file_owner_not_windows(tmp_path, monkeypatch):
    monkeypatch.setattr(photos.sys, "platform", "linux")
    assert photos.file_owner(make_jpeg(tmp_path / "a.jpg")) == (None, None)


@pytest.mark.parametrize("path, server", [("\\\\192.168.20.215\\фото товара\\1\\a.jpg", "192.168.20.215"),
                                          ("E:\\photos\\a.jpg", None)])
def test_file_server(path, server):
    assert photos.file_server(path) == server


# Папки 1–5 перечисляются один раз за разбор, а не на каждое фото
def test_process_inbox_lists_slots_once(roots, monkeypatch):
    main, site = roots
    make_jpeg(main / "1" / "39431.JPG", color=BLUE)
    make_inbox_folder(main, "39430", {"a.jpg": RED, "b.jpg": GREEN})
    make_inbox_folder(main, "39431", {"a.jpg": RED})
    listed = []
    real_scandir = os.scandir

    def counting_scandir(path=None):
        if isinstance(path, (str, Path)) and Path(path).parent.name in ("215", "35") and Path(path).name.isdigit():
            listed.append(Path(path).relative_to(main.parent).as_posix())
        return real_scandir(path) if path is not None else real_scandir()

    monkeypatch.setattr(photos.os, "scandir", counting_scandir)

    report, _ = process_inbox(main, site, {}, NOW)

    assert report.processed == [("39430", 2), ("39431", 1)]
    assert sorted(listed) == ["215/1", "215/2", "35/1", "35/2"]
    assert sorted(os.listdir(main / "1")) == ["39430.jpg", "39431.jpg"]
