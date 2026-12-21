import json
import logging
import os
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from services.epc import find_locations, normalize_number, render_crop, render_full, save_jpeg

logger = logging.getLogger(__name__)

EPC_SUBFOLDER = "epc"
# {id_in_1c: номер} — для каких номеров нарисованы картинки
MANIFEST = "manifest.json"
# Сколько первых ошибок идёт в карточку
ERRORS_SHOWN = 3
ERROR_TEXT_LIMIT = 100
# Сколько найденных в каталоге позиций рисуем за один запуск, остальное — в следующие ночи
# (у curl и IIS таймаут 10 минут). Поиск по каталогу быстрый и лимитом не ограничивается
DRAW_LIMIT = 1500
# Новым позициям (появились в 1С меньше недели назад) даём неделю на своё фото
NEW_PRODUCT_DELAY = timedelta(days=7)


class EpcCatalogError(Exception):
    """Каталог Mazda EPC не настроен или недоступен."""


@dataclass
class EpcPhotosReport:
    created: int = 0      # позиций, для которых нарисованы картинки в этот запуск
    removed: int = 0      # позиций, чьи картинки удалены
    kept: int = 0         # позиций с уже готовыми, актуальными картинками
    not_found: int = 0    # нет в каталоге / нет схемы
    waiting: int = 0      # новые позиции (< 7 дней), которые ждут своего фото
    pending: int = 0      # сколько ещё осталось нарисовать в следующие запуски
    errors: list[str] = field(default_factory=list)   # "<id>: <тип исключения>: <текст>"

    # Сколько позиций с картинками после запуска
    @property
    def total(self) -> int:
        return self.kept + self.created


# Путь к картинке позиции: slot 1 — обрезка, slot 2 — схема целиком
def epc_file(folder: Path, id_in_1c: int, slot: int) -> Path:
    return folder / f"{id_in_1c}_{slot}.jpg"


# Манифест из папки; нет файла или он битый — пустой (всё нарисуется заново)
def load_manifest(folder: Path) -> dict[int, str]:
    try:
        data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        return {int(key): str(value) for key, value in data.items()}
    except (OSError, ValueError, AttributeError):
        return {}


# Запись манифеста атомарно: во временный файл, потом замена
def save_manifest(folder: Path, manifest: dict[int, str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / MANIFEST
    temp = path.with_suffix(".tmp")
    data = {str(key): value for key, value in sorted(manifest.items())}
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)


# Что делать с позициями: (нарисовать: id → номер, удалить: id, оставить: id)
def plan(targets: dict[int, str], manifest: dict[int, str],
         folder: Path) -> tuple[dict[int, str], set[int], set[int]]:
    to_draw: dict[int, str] = {}
    to_keep: set[int] = set()
    for id_in_1c, number in sorted(targets.items()):
        ready = (manifest.get(id_in_1c) == number
                 and epc_file(folder, id_in_1c, 1).exists()
                 and epc_file(folder, id_in_1c, 2).exists())
        if ready:
            to_keep.add(id_in_1c)
        else:
            to_draw[id_in_1c] = number
    to_remove = {id_in_1c for id_in_1c in manifest if id_in_1c not in targets}
    return to_draw, to_remove, to_keep


# Удаление обеих картинок позиций; отсутствие файла — не ошибка
def remove_files(folder: Path, ids: set[int]) -> None:
    for id_in_1c in ids:
        for slot in (1, 2):
            epc_file(folder, id_in_1c, slot).unlink(missing_ok=True)


# Описание ошибки для отчёта
def error_line(id_in_1c: int, error: Exception) -> str:
    return f"{id_in_1c}: {type(error).__name__}: {str(error)[:ERROR_TEXT_LIMIT]}"


# Рисует и сохраняет обе картинки позиции
def draw_position(folder: Path, id_in_1c: int, location) -> None:
    save_jpeg(render_crop(location.tif, location.box), epc_file(folder, id_in_1c, 1))
    save_jpeg(render_full(location.tif, location.box), epc_file(folder, id_in_1c, 2))


# Основная работа: привести папку epc к списку целей
def make_epc_photos(targets: dict[int, str], folder: Path, catalog_root: Path,
                    limit: int = DRAW_LIMIT) -> EpcPhotosReport:
    report = EpcPhotosReport()
    manifest = load_manifest(folder)
    to_draw, to_remove, to_keep = plan(targets, manifest, folder)

    remove_files(folder, to_remove)
    for id_in_1c in to_remove:
        manifest.pop(id_in_1c, None)
    report.removed = len(to_remove)

    # Ищем сразу все номера; ненайденные обрабатываем без лимита, чтобы они не занимали очередь
    locations = find_locations(catalog_root, set(to_draw.values())) if to_draw else {}
    found: dict[int, str] = {}
    for id_in_1c, number in sorted(to_draw.items()):
        if number in locations:
            found[id_in_1c] = number
            continue
        report.not_found += 1
        # Раньше схема была, а теперь нет — старые картинки не оставляем
        if id_in_1c in manifest:
            remove_files(folder, {id_in_1c})
            del manifest[id_in_1c]

    # Рисуем за один запуск первые limit найденных по возрастанию id
    batch = dict(list(found.items())[:limit])
    report.pending = max(0, len(found) - limit)
    for id_in_1c, number in batch.items():
        location = locations[number]
        try:
            draw_position(folder, id_in_1c, location)
        except Exception as e:
            logger.warning(f"Схема EPC для {id_in_1c} не нарисована: {type(e).__name__}")
            report.errors.append(error_line(id_in_1c, e))
            # Старые картинки прежнего номера не оставляем
            if id_in_1c in manifest:
                remove_files(folder, {id_in_1c})
                del manifest[id_in_1c]
            continue
        manifest[id_in_1c] = number
        report.created += 1

    save_manifest(folder, manifest)
    report.kept = len(to_keep)
    return report


# Цели: активные позиции без услуг, без своего фото и с номером → {id_in_1c: нормализованный номер}
def create_epc_photos(session, today: date | None = None) -> EpcPhotosReport:
    # Импорты здесь, чтобы верхний уровень модуля оставался без sqlalchemy и config
    from config import get_settings
    from services import pricelists

    today = today or date.today()
    settings = get_settings()
    if not settings.epc_folder:
        raise EpcCatalogError("В .env не задан EPCFOLDER")
    catalog_root = Path(settings.epc_folder)
    if not catalog_root.is_dir():
        raise EpcCatalogError(f"Нет папки каталога {catalog_root}")

    own_photos = pricelists.build_photo_index(Path(settings.photos_folder), settings.photos_url)
    targets: dict[int, str] = {}
    waiting = 0
    for product in pricelists.load_active_products(session):
        if pricelists.SERVICE in product.name or product.id_in_1c in own_photos:
            continue
        number = normalize_number(product.number)
        if not number:
            continue
        if product.first_seen_at and product.first_seen_at > today - NEW_PRODUCT_DELAY:
            waiting += 1
            continue
        targets[product.id_in_1c] = number
    report = make_epc_photos(targets, Path(settings.photos_folder) / EPC_SUBFOLDER, catalog_root)
    report.waiting = waiting
    return report
