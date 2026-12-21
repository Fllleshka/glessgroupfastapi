from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from services import epc_photos
from services.epc_photos import (EpcPhotosReport, epc_file, load_manifest, save_manifest, plan, remove_files,
                                 make_epc_photos, error_line, MANIFEST)


# Готовая пара картинок позиции
def make_pair(folder: Path, id_in_1c: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for slot in (1, 2):
        epc_file(folder, id_in_1c, slot).write_bytes(b"jpeg")


# Подмена функций рисования: маленькие картинки, ошибка для позиции из bad
def fake_drawing(monkeypatch, found: dict[str, str], bad: set[str] | None = None):
    locations = {number: SimpleNamespace(tif=Path(f"{number}.tif"), box=(0, 0, 1, 1)) for number in found}
    monkeypatch.setattr(epc_photos, "find_locations", lambda root, numbers: {n: locations[n] for n in numbers
                                                                             if n in locations})

    def render(tif, box):
        if tif.stem in (bad or set()):
            raise ValueError("битый TIF " + "x" * 200)
        return Image.new("RGB", (8, 6), (255, 255, 255))

    monkeypatch.setattr(epc_photos, "render_crop", render)
    monkeypatch.setattr(epc_photos, "render_full", render)


def test_epc_file(tmp_path):
    assert epc_file(tmp_path, 123, 2) == tmp_path / "123_2.jpg"


def test_manifest_roundtrip(tmp_path):
    save_manifest(tmp_path / "epc", {2: "BBB", 1: "AAA"})

    assert load_manifest(tmp_path / "epc") == {1: "AAA", 2: "BBB"}
    assert not (tmp_path / "epc" / "manifest.tmp").exists()


def test_manifest_missing_and_broken(tmp_path):
    assert load_manifest(tmp_path) == {}
    (tmp_path / MANIFEST).write_text("{не json", encoding="utf-8")
    assert load_manifest(tmp_path) == {}
    (tmp_path / MANIFEST).write_text("[1, 2]", encoding="utf-8")
    assert load_manifest(tmp_path) == {}


def test_plan(tmp_path):
    for id_in_1c in (2, 3, 4, 5):
        make_pair(tmp_path, id_in_1c)
    epc_file(tmp_path, 3, 2).unlink()
    targets = {1: "N1", 2: "N2", 3: "N3", 4: "NEW", 5: "N5"}
    manifest = {2: "N2", 3: "N3", 4: "OLD", 5: "N5", 6: "N6"}

    to_draw, to_remove, to_keep = plan(targets, manifest, tmp_path)

    # 1 — новая, 3 — нет второго файла, 4 — сменился номер
    assert to_draw == {1: "N1", 3: "N3", 4: "NEW"}
    # 6 ушла из целей
    assert to_remove == {6}
    assert to_keep == {2, 5}


def test_plan_all_actual(tmp_path):
    make_pair(tmp_path, 1)

    assert plan({1: "N1"}, {1: "N1"}, tmp_path) == ({}, set(), {1})


def test_remove_files(tmp_path):
    make_pair(tmp_path, 1)
    epc_file(tmp_path, 2, 1).write_bytes(b"jpeg")

    remove_files(tmp_path, {1, 2, 3})

    assert list(tmp_path.iterdir()) == []


def test_error_line():
    line = error_line(7, ValueError("x" * 300))

    assert line == "7: ValueError: " + "x" * 100


def test_report_total():
    assert EpcPhotosReport(created=2, kept=5, removed=1, not_found=4).total == 7


def test_make_epc_photos(tmp_path, monkeypatch):
    folder = tmp_path / "epc"
    make_pair(folder, 1)
    make_pair(folder, 9)
    save_manifest(folder, {1: "AAA", 9: "OLD"})
    fake_drawing(monkeypatch, {"BBB": "", "CCC": "", "DDD": ""}, bad={"DDD"})
    targets = {1: "AAA", 2: "BBB", 3: "CCC", 4: "DDD", 5: "ZZZ"}

    report = make_epc_photos(targets, folder, tmp_path / "catalog")

    assert (report.created, report.removed, report.kept, report.not_found) == (2, 1, 1, 1)
    assert report.total == 3
    assert report.errors[0].startswith("4: ValueError: битый TIF")
    assert sorted(path.name for path in folder.iterdir()) == ["1_1.jpg", "1_2.jpg", "2_1.jpg", "2_2.jpg",
                                                              "3_1.jpg", "3_2.jpg", "manifest.json"]
    assert load_manifest(folder) == {1: "AAA", 2: "BBB", 3: "CCC"}
    with Image.open(folder / "2_1.jpg") as image:
        assert image.size == (8, 6)


def test_make_epc_photos_not_found_removes_old(tmp_path, monkeypatch):
    folder = tmp_path / "epc"
    make_pair(folder, 1)
    save_manifest(folder, {1: "OLD"})
    fake_drawing(monkeypatch, {})

    report = make_epc_photos({1: "NEW"}, folder, tmp_path / "catalog")

    assert (report.created, report.not_found, report.removed) == (0, 1, 0)
    assert not epc_file(folder, 1, 1).exists()
    assert not epc_file(folder, 1, 2).exists()
    assert load_manifest(folder) == {}


def test_make_epc_photos_limit(tmp_path, monkeypatch):
    folder = tmp_path / "epc"
    # Ненайденные с малыми id не съедают лимит
    fake_drawing(monkeypatch, {"CCC": "", "DDD": "", "EEE": ""})
    asked = []
    original = epc_photos.find_locations

    def spy(root, numbers):
        asked.append(set(numbers))
        return original(root, numbers)

    monkeypatch.setattr(epc_photos, "find_locations", spy)
    targets = {1: "AAA", 2: "BBB", 3: "CCC", 4: "DDD", 5: "EEE"}

    report = make_epc_photos(targets, folder, tmp_path / "catalog", limit=2)

    assert (report.created, report.not_found, report.pending) == (2, 2, 1)
    assert asked == [{"AAA", "BBB", "CCC", "DDD", "EEE"}]
    assert load_manifest(folder) == {3: "CCC", 4: "DDD"}
    assert not epc_file(folder, 5, 1).exists()


def test_make_epc_photos_error_removes_old(tmp_path, monkeypatch):
    folder = tmp_path / "epc"
    make_pair(folder, 1)
    save_manifest(folder, {1: "OLD"})
    fake_drawing(monkeypatch, {"NEW": ""}, bad={"NEW"})

    report = make_epc_photos({1: "NEW"}, folder, tmp_path / "catalog")

    assert (report.created, len(report.errors)) == (0, 1)
    assert not epc_file(folder, 1, 1).exists()
    assert not epc_file(folder, 1, 2).exists()
    assert load_manifest(folder) == {}


def test_make_epc_photos_nothing_to_draw(tmp_path, monkeypatch):
    folder = tmp_path / "epc"
    make_pair(folder, 1)
    save_manifest(folder, {1: "AAA"})

    def forbidden(root, numbers):
        raise AssertionError("каталог не должен читаться")

    monkeypatch.setattr(epc_photos, "find_locations", forbidden)

    report = make_epc_photos({1: "AAA"}, folder, tmp_path / "catalog")

    assert (report.created, report.kept, report.total) == (0, 1, 1)
