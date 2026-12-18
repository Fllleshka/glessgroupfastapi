import importlib.util
import json
from pathlib import Path

import pytest

# deploy/ — не пакет, а папка скриптов: модуль загружаем по пути
spec = importlib.util.spec_from_file_location("audit_summary", Path(__file__).resolve().parent.parent / "audit_summary.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

# Сокращённый отчёт pip-audit --format json: уязвимый пакет (одна уязвимость повторена — так бывает
# в настоящих отчётах), чистый, пропущенный (нет на PyPI) и ещё один уязвимый
REPORT = {
    "dependencies": [
        {"name": "requests", "version": "2.31.0",
         "vulns": [{"id": "GHSA-9wx4-h78v-vm56", "fix_versions": ["2.32.0"]},
                   {"id": "PYSEC-2024-1", "fix_versions": ["2.32.0"]},
                   {"id": "GHSA-9wx4-h78v-vm56", "fix_versions": ["2.32.0"]}]},
        {"name": "fastapi", "version": "0.116.1", "vulns": []},
        {"name": "pywin32", "skip_reason": "Dependency not found on PyPI"},
        {"name": "jinja2", "version": "3.1.3", "vulns": [{"id": "GHSA-h75v-3vvj-5mfj", "fix_versions": ["3.1.4"]}]},
    ],
    "fixes": [],
}


def test_vulnerable():
    assert audit.vulnerable(REPORT) == [("requests", "2.31.0", ["GHSA-9wx4-h78v-vm56", "PYSEC-2024-1"]),
                                        ("jinja2", "3.1.3", ["GHSA-h75v-3vvj-5mfj"])]
    assert audit.vulnerable({"dependencies": []}) == []
    assert audit.vulnerable({}) == []


@pytest.mark.parametrize("report, expected", [
    (REPORT, {"vulns": "3", "packages": "requests, jinja2"}),
    ({"dependencies": [{"name": "fastapi", "version": "0.116.1", "vulns": []}]}, {"vulns": "0", "packages": ""}),
])
def test_outputs(report, expected):
    assert audit.outputs(audit.vulnerable(report)) == expected


def test_main_writes_outputs(tmp_path, monkeypatch, capsys):
    report_file = tmp_path / "audit.json"
    report_file.write_text(json.dumps(REPORT), encoding="utf-8")
    output = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    assert audit.main(report_file) == 0

    assert output.read_text(encoding="utf-8") == "vulns=3\npackages=requests, jinja2\n"
    assert "::warning::jinja2 3.1.3: GHSA-h75v-3vvj-5mfj" in capsys.readouterr().out


# Отчёта нет или он битый (pip-audit не смог выполниться) — vulns=error, код 0: деплой не роняем
@pytest.mark.parametrize("content", [None, "не json"])
def test_main_bad_report(tmp_path, monkeypatch, content):
    report_file = tmp_path / "audit.json"
    if content is not None:
        report_file.write_text(content, encoding="utf-8")
    output = tmp_path / "github_output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    assert audit.main(report_file) == 0
    assert output.read_text(encoding="utf-8") == "vulns=error\npackages=\n"
