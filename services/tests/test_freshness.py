from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from services import freshness
from services.freshness import check_files, stale_files, FileCheck, local_mtime, check_status, age_hours
from services.smb import SmbUnavailableError, SmbFileNotFoundError

NOW = datetime(2026, 12, 12, 2, 0)


@pytest.fixture(autouse=True)
def fake_settings(monkeypatch, tmp_path):
    settings = SimpleNamespace(products_file="\\\\server\\share\\tovar_out_new.xml", pricelists_folder=str(tmp_path))
    monkeypatch.setattr(freshness, "get_settings", lambda: settings)
    return settings


# Все файлы свежие: выгрузка по SMB, прайсы в папке; порядок — как в карточке
def test_check_files_fresh(tmp_path):
    asked = []

    def pricelist_mtime(path):
        asked.append(path.name)
        return NOW - timedelta(hours=1)

    checks = check_files(lambda path: NOW - timedelta(hours=3), pricelist_mtime)

    assert [check.title for check in checks] == ["Выгрузка 1С (tovar_out_new.xml)", "dromoutputinstock.xml",
                                                 "dromoutputonrequest.xml", "avitooutputinstock.xml",
                                                 "avitooutputinstock_tofix.xlsx", "vkontakte.xml",
                                                 "2gisoutputinstock.yml"]
    assert asked == [title for title in [c.title for c in checks][1:]]
    assert stale_files(checks, NOW) == []


# Старый файл, нет файла, нет доступа к выгрузке
def test_check_files_stale():
    def products_mtime(path):
        raise SmbUnavailableError("Сетевой диск недоступен или неверные логин и пароль")

    def pricelist_mtime(path):
        if path.name == "vkontakte.xml":
            raise FileNotFoundError(path)
        if path.name == "dromoutputinstock.xml":
            return NOW - timedelta(hours=25)
        return NOW - timedelta(hours=24)   # ровно сутки — ещё свежий

    stale = stale_files(check_files(products_mtime, pricelist_mtime), NOW)

    assert stale == [
        FileCheck("Выгрузка 1С (tovar_out_new.xml)", error="Сетевой диск недоступен или неверные логин и пароль"),
        FileCheck("dromoutputinstock.xml", modified=NOW - timedelta(hours=25)),
        FileCheck("vkontakte.xml", missing=True),
    ]


def test_check_files_products_missing():
    def products_mtime(path):
        raise SmbFileNotFoundError("Файл не найден.")

    checks = check_files(products_mtime, lambda path: NOW)
    assert checks[0] == FileCheck("Выгрузка 1С (tovar_out_new.xml)", missing=True)


# Настоящие файлы в папке: время изменения и отсутствующий файл
def test_check_files_local(tmp_path):
    (tmp_path / "vkontakte.xml").write_text("x")
    checks = check_files(lambda path: NOW, local_mtime)
    by_title = {check.title: check for check in checks}
    assert by_title["vkontakte.xml"].modified is not None
    assert by_title["2gisoutputinstock.yml"].missing is True


# Статус файла для дашборда: все четыре исхода
@pytest.mark.parametrize("check, expected", [
    (FileCheck("vkontakte.xml", modified=datetime(2026, 12, 23, 1, 0)), "ok"),
    (FileCheck("vkontakte.xml", modified=datetime(2026, 12, 21, 1, 0)), "stale"),
    (FileCheck("vkontakte.xml", missing=True), "missing"),
    (FileCheck("vkontakte.xml", error="нет доступа"), "error"),
])
def test_check_status(check, expected):
    now = datetime(2026, 12, 23, 2, 0)
    assert check_status(check, now) == expected


# Возраст файла в часах с одним знаком; без времени изменения — None
@pytest.mark.parametrize("modified, expected", [
    (datetime(2026, 12, 23, 1, 0), 1.0),
    (datetime(2026, 12, 21, 23, 45), 26.2),
    (datetime(2026, 12, 23, 0, 20), 1.7),
    (None, None),
])
def test_age_hours(modified, expected):
    now = datetime(2026, 12, 23, 2, 0)
    assert age_hours(FileCheck("vkontakte.xml", modified=modified), now) == expected
