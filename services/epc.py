"""Mazda EPC: поиск схемы и выноски по номеру детали и отрисовка картинок.

Каталог лежит на сервере: база Paradox (.DB) + схемы TIFF. Модуль только читает.
Цепочка: номер → BTCENTX (раздел, код выноски) → схемы раздела (BTCEILB, BTCESES)
→ BTCECHR (рамка выноски на схеме) → TIF.
"""
import configparser
import math
import os
import re
import struct
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

EPC_SIZE = (1440, 1080)  # размер обеих картинок
CROP_MIN_WIDTH = 560     # минимальная ширина окна обрезки в пикселях TIF (высота = 3/4)
CROP_MARGIN = 70         # поле вокруг выноски и конца линии

Box = tuple[int, int, int, int]

# Типы полей Paradox: код → буква (нужны только A и S, остальные читаются как None)
FIELD_TYPES = {0x01: "A", 0x02: "D", 0x03: "S", 0x04: "I", 0x05: "$", 0x06: "N", 0x09: "L", 0x0C: "M",
               0x0D: "B", 0x0E: "F", 0x0F: "O", 0x10: "G", 0x14: "T", 0x15: "@", 0x16: "+", 0x17: "#",
               0x18: "Y"}


class ParadoxTable:
    """Таблица Paradox (.DB), только чтение."""

    def __init__(self, path: Path):
        data = self.data = Path(path).read_bytes()
        self.record_size, self.header_size = struct.unpack_from("<HH", data, 0)
        file_type, block_kb = data[4], data[5]
        self.block_size = block_kb * 1024
        self.first_block = struct.unpack_from("<H", data, 0x0E)[0]
        count = struct.unpack_from("<H", data, 0x21)[0]
        version = data[0x39]
        start = 0x78 if version >= 5 and file_type in (0, 2) else 0x58
        specs = [(FIELD_TYPES.get(data[start + 2 * i], "?"), data[start + 2 * i + 1]) for i in range(count)]
        pos = start + 2 * count + 4 + 4 * count + (261 if version >= 0x0C else 79)
        names = []
        for _ in range(count):
            end = data.index(b"\0", pos)
            names.append(data[pos:end].decode("cp1252", "replace"))
            pos = end + 1
        # имя поля → (смещение в записи, тип, размер)
        self.layout: dict[str, tuple[int, str, int]] = {}
        offset = 0
        for name, (kind, size) in zip(names, specs):
            self.layout[name] = (offset, kind, size)
            offset += size
        self.fields = names

    def rows(self, names: list[str]) -> Iterator[tuple]:
        """Значения только нужных полей, запись за записью."""
        data = self.data
        wanted = [self.layout[name] for name in names]
        block, seen = self.first_block, set()
        while block and block not in seen:  # защита от цикла в цепочке блоков
            seen.add(block)
            base = self.header_size + (block - 1) * self.block_size
            following, _, add = struct.unpack_from("<HHh", data, base)
            count = add // self.record_size + 1 if add >= 0 else 0
            for index in range(count):
                record = base + 6 + index * self.record_size
                yield tuple(self.value(data[record + o:record + o + s], kind, s) for o, kind, s in wanted)
            block = following

    @staticmethod
    def value(raw: bytes, kind: str, size: int) -> str | int | None:
        if kind == "A":
            return raw.split(b"\0")[0].decode("cp1252", "replace")
        if kind in ("S", "I"):
            number = int.from_bytes(raw, "big")
            if number == 0:
                return None
            bits = 8 * size
            unsigned = number ^ (1 << (bits - 1))
            return unsigned - (1 << bits) if unsigned >= 1 << (bits - 1) else unsigned
        return None


@dataclass(frozen=True)
class EpcLocation:
    number: str
    catalog: str
    illustration: str
    box: Box
    tif: Path


def normalize_number(text: str | None) -> str:
    """Верхний регистр, только латиница и цифры."""
    return re.sub(r"[^0-9A-Z]", "", (text or "").upper())


def catalog_volumes(root: Path) -> list[Path]:
    """Тома каталога: из MAZEPC.INI, а без него — подпапки корня с BTCECHR.DB."""
    root = Path(root)
    ini = root / "MAZEPC.INI"
    found: list[Path] = []
    if ini.exists():
        config = configparser.ConfigParser(strict=False, interpolation=None)
        config.read(ini, encoding="cp1252")
        if config.has_section("ExecEnv"):
            for key, value in config.items("ExecEnv"):
                if key.startswith("datapath") and "," in value:
                    path = value.split(",", 1)[1].strip()
                    if path and Path(path).is_dir():
                        found.append(Path(path))
    if found:
        return found
    if not root.is_dir():
        return []
    return sorted(d for d in root.iterdir() if (d / "BTCECHR.DB").exists())


def catalog_names(root: Path) -> dict[str, str]:
    """Папка каталога → «модель кузов год»."""
    path = Path(root) / "LOCAL" / "BTCECAT.DB"
    if not path.exists():
        return {}
    rows = ParadoxTable(path).rows(["XC26GPCG", "XC26CRNM", "VIN", "XC26CYYF"])
    return {code: " ".join(str(p) for p in (model, body, year) if p) for code, model, body, year in rows}


def read_callouts(volume: Path) -> dict[str, dict[str, Box]]:
    """Схема → {текст выноски: рамка}. Строки без правого края пропускаем."""
    result: dict[str, dict[str, Box]] = defaultdict(dict)
    names = ["XC26ILFL", "XC26ECHR", "XC26ECXS", "XC26ECYS", "XC26ECXE", "XC26ECYE"]
    for ilfl, label, x1, y1, x2, y2 in ParadoxTable(volume / "BTCECHR.DB").rows(names):
        if x2:
            result[ilfl][label] = (x1 or 0, y1 or 0, x2, y2 or 0)
    return result


def read_images(volume: Path) -> dict[str, Path]:
    """Код схемы (верхний регистр) → TIF, поиск рекурсивный."""
    folder = volume / "image"
    if not folder.exists():
        return {}
    return {p.stem.upper(): p for p in folder.rglob("*") if p.suffix.upper() == ".TIF"}


def read_sections(catalog: Path) -> dict[str, list[str]]:
    """Раздел → схемы из BTCEILB и BTCESES, порядок как в файлах, без дублей."""
    sections: dict[str, list[str]] = defaultdict(list)
    for table in ("BTCEILB", "BTCESES"):
        path = catalog / f"{table}.DB"
        if not path.exists():
            continue
        for psno, ilfl in ParadoxTable(path).rows(["XC26PSNO", "XC26ILFL"]):
            if ilfl not in sections[psno]:
                sections[psno].append(ilfl)
    return sections


def find_in_catalog(catalog: Path, numbers: set[str], boxes: dict[str, dict[str, Box]],
                    tifs: dict[str, Path], found: dict[str, EpcLocation]) -> None:
    """Дополняет found номерами из одного каталога."""
    sections = read_sections(catalog)
    for psno, code, part in ParadoxTable(catalog / "BTCENTX.DB").rows(["XC26PSNO", "XC20DCOD", "XC26APRT"]):
        if part not in numbers or part in found:
            continue
        for ilfl in sections.get(psno, ()):
            box = boxes.get(ilfl, {}).get(code)
            tif = tifs.get(ilfl.upper())
            if box and tif:
                found[part] = EpcLocation(part, catalog.name, ilfl, box, tif)
                break


def find_locations(root: Path, numbers: set[str]) -> dict[str, EpcLocation]:
    """Первое найденное место на схеме для каждого номера (номера уже нормализованы)."""
    found: dict[str, EpcLocation] = {}
    for volume in catalog_volumes(root):
        if len(found) == len(numbers):
            break
        boxes, tifs = read_callouts(volume), read_images(volume)
        for catalog in sorted(d for d in volume.iterdir() if (d / "BTCENTX.DB").exists()):
            find_in_catalog(catalog, numbers, boxes, tifs, found)
    return found


def trace_leader(gray: Image.Image, box: Box, max_length: int = 600) -> tuple[int, int] | None:
    """Конец самой длинной линии, идущей от рамки выноски; None, если линии нет."""
    pixels = gray.load()
    width, height = gray.size

    def dark(x: float, y: float) -> bool:
        ix, iy = int(x), int(y)
        return 0 <= ix < width and 0 <= iy < height and pixels[ix, iy] < 140

    x1, y1, x2, y2 = box
    starts = []
    for d in range(3, 15):
        for x in range(x1, x2 + 1):
            starts += [(x, y1 - d), (x, y2 + d)]
        for y in range(y1, y2 + 1):
            starts += [(x1 - d, y), (x2 + d, y)]
    starts = [s for s in starts if dark(*s)]
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    best_length, best_end = 0.0, None
    for sx, sy in starts:
        for k in range(48):
            angle = 2 * math.pi * k / 48
            dx, dy = math.cos(angle), math.sin(angle)
            if (sx - cx) * dx + (sy - cy) * dy <= 0:  # только от рамки
                continue
            end, misses = (sx, sy), 0
            for n in range(max_length):
                x, y = sx + dx * n, sy + dy * n
                if dark(x, y) or dark(x + dy, y - dx) or dark(x - dy, y + dx):
                    misses, end = 0, (x, y)
                else:
                    misses += 1
                    if misses > 2:
                        break
            length = math.hypot(end[0] - sx, end[1] - sy)
            if length > best_length:
                best_length, best_end = length, (int(round(end[0])), int(round(end[1])))
    return best_end


def crop_window(box: Box, end: tuple[int, int] | None, size: tuple[int, int]) -> Box:
    """Окно 4:3 вокруг рамки и конца линии, внутри картинки."""
    width, height = size
    x1, y1, x2, y2 = box
    ex, ey = end if end else ((x1 + x2) // 2, (y1 + y2) // 2)
    left, right = min(x1, ex) - CROP_MARGIN, max(x2, ex) + CROP_MARGIN
    top, bottom = min(y1, ey) - CROP_MARGIN, max(y2, ey) + CROP_MARGIN
    w = max(right - left, CROP_MIN_WIDTH)
    h = max(bottom - top, CROP_MIN_WIDTH * 3 / 4)
    if w / h > 4 / 3:
        h = w * 3 / 4
    else:
        w = h * 4 / 3
    cx, cy = (left + right) / 2, (top + bottom) / 2
    if w > width:  # окно больше картинки: сжимаем с сохранением 4:3
        w, h = width, width * 3 / 4
    if h > height:
        w, h = height * 4 / 3, height
    w, h = int(w), int(h)
    new_left = int(min(max(cx - w / 2, 0), width - w))
    new_top = int(min(max(cy - h / 2, 0), height - h))
    return new_left, new_top, new_left + w, new_top + h


def highlight(image: Image.Image, box: Box, offset: tuple[float, float] = (0, 0),
              scale: float = 1.0) -> Image.Image:
    """Жёлтая заливка и красная рамка вокруг выноски."""
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    x1, y1, x2, y2 = [(v - o) * scale for v, o in zip(box, offset * 2)]
    pad = 6 * scale
    ImageDraw.Draw(overlay).rectangle([x1 - pad, y1 - pad, x2 + pad, y2 + pad], fill=(255, 230, 0, 110),
                                      outline=(220, 0, 0, 255), width=int(max(3, 3 * scale)))
    return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")


def render_crop(tif: Path, box: Box) -> Image.Image:
    """Обрезка вокруг выноски и конца её линии, увеличенная до EPC_SIZE."""
    with Image.open(tif) as opened:
        source = opened.convert("L")
    window = crop_window(box, trace_leader(source, box), source.size)
    scale = EPC_SIZE[0] / (window[2] - window[0])
    part = source.crop(window).resize(EPC_SIZE, Image.LANCZOS)
    return highlight(part, box, (window[0], window[1]), scale)


def render_full(tif: Path, box: Box) -> Image.Image:
    """Вся схема, вписанная в белый фон 4:3 по центру, с выделением."""
    with Image.open(tif) as opened:
        source = opened.convert("L")
    scale = min(EPC_SIZE[0] / source.width, EPC_SIZE[1] / source.height)
    fitted = source.resize((max(1, round(source.width * scale)), max(1, round(source.height * scale))),
                           Image.LANCZOS)
    left, top = (EPC_SIZE[0] - fitted.width) // 2, (EPC_SIZE[1] - fitted.height) // 2
    canvas = Image.new("L", EPC_SIZE, 255)
    canvas.paste(fitted, (left, top))
    return highlight(canvas, box, (-left / scale, -top / scale), scale)


def save_jpeg(image: Image.Image, path: Path) -> None:
    """JPEG quality=90, атомарно через .tmp."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    image.convert("RGB").save(temp, format="JPEG", quality=90)
    os.replace(temp, path)
