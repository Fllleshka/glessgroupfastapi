import struct
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from services import epc

HEADER_SIZE = 0x800
BLOCK_SIZE = 1024


def write_paradox(path: Path, fields: list[tuple[str, str, int]], rows: list[tuple]) -> None:
    """Минимальный .DB: версия 0x0C, тип 0, блоки по 1 КБ, поля Alpha ('A') и Short ('S')."""
    record_size = sum(size for _, _, size in fields)
    per_block = (BLOCK_SIZE - 6) // record_size
    chunks = [rows[i:i + per_block] for i in range(0, len(rows), per_block)] or [[]]
    header = bytearray(HEADER_SIZE)
    struct.pack_into("<HH", header, 0, record_size, HEADER_SIZE)
    header[4], header[5] = 0, 1
    struct.pack_into("<I", header, 6, len(rows))
    struct.pack_into("<H", header, 0x0E, 1)
    struct.pack_into("<H", header, 0x21, len(fields))
    header[0x39] = 0x0C
    for i, (_, kind, size) in enumerate(fields):
        header[0x78 + 2 * i] = 0x01 if kind == "A" else 0x03
        header[0x78 + 2 * i + 1] = size
    names = b"".join(name.encode("cp1252") + b"\0" for name, _, _ in fields)
    names_at = 0x78 + 2 * len(fields) + 4 + 4 * len(fields) + 261
    header[names_at:names_at + len(names)] = names
    body = bytearray()
    for number, chunk in enumerate(chunks, start=1):
        block = bytearray(BLOCK_SIZE)
        following = number + 1 if number < len(chunks) else 0
        add = (len(chunk) - 1) * record_size if chunk else -record_size
        struct.pack_into("<HHh", block, 0, following, number - 1, add)
        for index, row in enumerate(chunk):
            at = 6 + index * record_size
            for value, (_, kind, size) in zip(row, fields):
                if kind == "A":
                    raw = value.encode("cp1252")[:size].ljust(size, b"\0")
                elif value is None:
                    raw = bytes(size)
                else:
                    raw = (((value % (1 << 16)) ^ 0x8000)).to_bytes(2, "big")
                block[at:at + size] = raw
                at += size
        body += block
    path.write_bytes(bytes(header) + bytes(body))


def write_tif(path: Path, size: tuple[int, int] = (800, 600)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("L", size, 255).save(path)


def write_volume(volume: Path, callouts: list[tuple], tifs: list[str]) -> None:
    """Том с выносками (схема, текст, x1, y1, x2, y2) и пустыми TIF."""
    volume.mkdir(parents=True, exist_ok=True)
    fields = [("XC26ILFL", "A", 8), ("XC26ECHR", "A", 8), ("XC26ECXS", "S", 2), ("XC26ECYS", "S", 2),
              ("XC26ECXE", "S", 2), ("XC26ECYE", "S", 2)]
    write_paradox(volume / "BTCECHR.DB", fields, callouts)
    for name in tifs:
        write_tif(volume / "image" / "sub" / f"{name}.tif")


def write_catalog(volume: Path, name: str, parts: list[tuple], ilb: list[tuple], ses: list[tuple]) -> None:
    catalog = volume / name
    catalog.mkdir()
    write_paradox(catalog / "BTCENTX.DB", [("XC26PSNO", "A", 6), ("XC20DCOD", "A", 6), ("XC26APRT", "A", 12)],
                  parts)
    pair = [("XC26PSNO", "A", 6), ("XC26ILFL", "A", 8)]
    write_paradox(catalog / "BTCEILB.DB", pair, ilb)
    write_paradox(catalog / "BTCESES.DB", pair, ses)


# ---------- ParadoxTable ----------

def test_paradox_reads_alpha_and_short(tmp_path):
    path = tmp_path / "T.DB"
    fields = [("NAME", "A", 10), ("VAL", "S", 2)]
    write_paradox(path, fields, [("Café", 437), ("abc", -5), ("", None)])
    table = epc.ParadoxTable(path)
    assert table.fields == ["NAME", "VAL"]
    assert list(table.rows(["VAL", "NAME"])) == [(437, "Café"), (-5, "abc"), (None, "")]


def test_paradox_reads_several_blocks(tmp_path):
    path = tmp_path / "T.DB"
    rows = [(f"N{i}", i) for i in range(300)]  # запись 12 байт, в блок влезает 84
    write_paradox(path, [("NAME", "A", 10), ("VAL", "S", 2)], rows)
    assert list(epc.ParadoxTable(path).rows(["NAME", "VAL"])) == rows


# ---------- normalize_number ----------

@pytest.mark.parametrize("text, expected", [
    ("B25D-33-23X", "B25D3323X"),
    (" bp4k 59 590 ", "BP4K59590"),
    (None, ""),
    ("", ""),
])
def test_normalize_number(text, expected):
    assert epc.normalize_number(text) == expected


# ---------- catalog_volumes ----------

def test_catalog_volumes_from_ini(tmp_path):
    a, b = tmp_path / "vols" / "A1", tmp_path / "vols" / "B1"
    a.mkdir(parents=True)
    b.mkdir()
    (tmp_path / "MAZEPC.INI").write_text(
        f"[ExecEnv]\nDataPath1=A1,{a}\nDataPath2=\nDataPath3=B1,{b}\nDataPath4=C1,{tmp_path / 'gone'}\n",
        encoding="cp1252")
    assert epc.catalog_volumes(tmp_path) == [a, b]


def test_catalog_volumes_without_ini(tmp_path):
    for name in ("B1", "A1"):
        write_volume(tmp_path / name, [], [])
    (tmp_path / "LOCAL").mkdir()
    assert epc.catalog_volumes(tmp_path) == [tmp_path / "A1", tmp_path / "B1"]


def test_catalog_names(tmp_path):
    assert epc.catalog_names(tmp_path) == {}
    (tmp_path / "LOCAL").mkdir()
    fields = [("XC26GPCG", "A", 8), ("XC26CRNM", "A", 12), ("VIN", "A", 4), ("XC26CYYF", "A", 4)]
    write_paradox(tmp_path / "LOCAL" / "BTCECAT.DB", fields, [("AEBA11", "MAZDA3", "BK", "2006")])
    assert epc.catalog_names(tmp_path) == {"AEBA11": "MAZDA3 BK 2006"}


# ---------- find_locations ----------

@pytest.fixture
def mini_catalog(tmp_path):
    """Том A1: номер через BTCEILB и без TIF. Том B1: номер через BTCESES, номер без выноски, дубль."""
    a1, b1 = tmp_path / "A1", tmp_path / "B1"
    write_volume(a1, [("ILL1", "09010", 10, 20, 50, 40), ("ILL3", "11111", 1, 2, 3, 4)], ["ILL1"])
    write_catalog(a1, "CAT1",
                  [("S1", "09010", "BR5H09010A"), ("S2", "11111", "NOTIF0001"), ("S1", "77777", "NOCALL0001")],
                  ilb=[("S1", "ILL1"), ("S2", "ILL3")], ses=[])
    write_volume(b1, [("ILL2", "22222", 5, 6, 70, 80), ("ILL1", "09010", 99, 99, 120, 120)], ["ILL2", "ILL1"])
    write_catalog(b1, "CAT2",
                  [("S9", "22222", "SESONLY001"), ("S1", "09010", "BR5H09010A")],
                  ilb=[("S1", "ILL1")], ses=[("S9", "ILL2")])
    return tmp_path


def test_find_locations_through_both_tables(mini_catalog):
    found = epc.find_locations(mini_catalog, {"BR5H09010A", "SESONLY001"})
    assert found["BR5H09010A"].illustration == "ILL1"
    assert found["BR5H09010A"].catalog == "CAT1"
    assert found["BR5H09010A"].box == (10, 20, 50, 40)
    assert found["BR5H09010A"].tif == mini_catalog / "A1" / "image" / "sub" / "ILL1.tif"
    assert found["SESONLY001"].illustration == "ILL2"
    assert found["SESONLY001"].catalog == "CAT2"


def test_find_locations_skips_missing_tif_and_callout(mini_catalog):
    # NOTIF0001: выноска есть, TIF нет; NOCALL0001: раздел есть, выноски 77777 нет; прочее — нет в каталоге
    assert epc.find_locations(mini_catalog, {"NOTIF0001", "NOCALL0001", "UNKNOWN"}) == {}


def test_find_locations_first_found_wins(mini_catalog):
    found = epc.find_locations(mini_catalog, {"BR5H09010A"})
    assert found["BR5H09010A"].box == (10, 20, 50, 40)  # из тома A1, а не из B1


# ---------- trace_leader ----------

def image_with_label(line_length: int | None) -> tuple[Image.Image, epc.Box]:
    image = Image.new("L", (400, 400), 255)
    draw = ImageDraw.Draw(image)
    box = (150, 100, 200, 118)
    draw.rectangle(box, outline=0)  # «надпись» рядом с рамкой выноски
    if line_length:
        draw.line([(175, 125), (175, 125 + line_length)], fill=0, width=1)
    return image, box


def test_trace_leader_finds_line_end():
    image, box = image_with_label(100)
    x, y = epc.trace_leader(image, box)
    assert abs(x - 175) <= 3
    assert abs(y - 225) <= 3


def test_trace_leader_without_line():
    image, box = image_with_label(None)
    image = Image.new("L", (400, 400), 255)  # совсем пустая схема
    assert epc.trace_leader(image, box) is None


# ---------- crop_window ----------

def test_crop_window_is_4_3_and_not_smaller_than_minimum():
    left, top, right, bottom = epc.crop_window((400, 300, 440, 320), (420, 400), (2000, 1500))
    assert (right - left) * 3 == (bottom - top) * 4
    assert right - left >= epc.CROP_MIN_WIDTH
    assert left <= 400 and right >= 440 and top <= 300 and bottom >= 400


def test_crop_window_inside_image_at_edges():
    assert epc.crop_window((0, 0, 30, 20), (10, 30), (2000, 1500))[:2] == (0, 0)
    left, top, right, bottom = epc.crop_window((1970, 1480, 2000, 1500), None, (2000, 1500))
    assert (right, bottom) == (2000, 1500)
    assert (right - left) * 3 == (bottom - top) * 4


def test_crop_window_without_end_is_centered_on_box():
    left, top, right, bottom = epc.crop_window((900, 700, 1000, 720), None, (2000, 1500))
    assert (left + right) // 2 == 950
    assert (top + bottom) // 2 == 710


def test_crop_window_small_image():
    left, top, right, bottom = epc.crop_window((100, 100, 140, 120), None, (500, 300))
    assert (left, top, right, bottom) == (0, 0, 400, 300)


# ---------- рисование ----------

def count_red(image: Image.Image) -> int:
    red, green, blue = image.split()
    mask = Image.eval(red, lambda v: v > 200)
    return sum(1 for m, g, b in zip(mask.tobytes(), green.tobytes(), blue.tobytes()) if m and g < 60 and b < 60)


def test_render_crop_and_full(tmp_path):
    image, box = image_with_label(100)
    tif = tmp_path / "ILL.tif"
    image.save(tif)
    for result in (epc.render_crop(tif, box), epc.render_full(tif, box)):
        assert result.size == epc.EPC_SIZE
        assert result.mode == "RGB"
        assert count_red(result) > 100


def test_render_full_keeps_white_margins(tmp_path):
    image, box = image_with_label(None)
    tif = tmp_path / "ILL.tif"
    image.save(tif)  # квадрат 400x400 вписывается по высоте, по бокам белые поля
    assert epc.render_full(tif, box).getpixel((5, 5)) == (255, 255, 255)


def test_save_jpeg(tmp_path):
    path = tmp_path / "new" / "folder" / "a.jpg"
    epc.save_jpeg(Image.new("RGB", (40, 30), (10, 20, 30)), path)
    assert Image.open(path).size == (40, 30)
    assert not list(path.parent.glob("*.tmp"))
