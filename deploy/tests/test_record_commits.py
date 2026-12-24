import subprocess
from datetime import datetime

import pytest

from database import dashboard_db
from deploy import record_commits

# Вывод git log в нашем формате: три записи, между ними перевод строки
LOG = (
    "ce85cff000000000000000000000000000000000\x1f1798000000\x1fДашборд: лента коммитов\x1f"
    "Данные пишутся при деплое.\n\nБез токенов GitHub.\n\n"
    "Co-Authored-By: Claude <noreply@anthropic.com>\nClaude-Session: https://claude.ai/code/x\n\x1e\n"
    "734e117000000000000000000000000000000000\x1f1797900000\x1fauth\x1f\x1e\n"
    "ed23420000000000000000000000000000000000\x1f1797800000\x1fТолько трейлеры\x1f"
    "Co-authored-by: Claude <noreply@anthropic.com>\n\x1e\n"
)


# Время коммита в местной зоне машины — так же, как считает модуль
def local(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp).isoformat(timespec="seconds")


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard_db, "dashboarddata", tmp_path / "dashboard.db")


# Подменяет запуск git: возвращает заданный вывод и запоминает вызов
def fake_git(monkeypatch, stdout="", returncode=0, stderr=""):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    monkeypatch.setattr(record_commits.subprocess, "run", run)
    return calls


def test_parse_log():
    assert record_commits.parse_log(LOG, "glessgroupfastapi") == [
        {"repo": "glessgroupfastapi", "sha": "ce85cff000000000000000000000000000000000",
         "committed_at": local(1798000000), "subject": "Дашборд: лента коммитов",
         "body": "Данные пишутся при деплое.\n\nБез токенов GitHub."},
        {"repo": "glessgroupfastapi", "sha": "734e117000000000000000000000000000000000",
         "committed_at": local(1797900000), "subject": "auth", "body": None},
        {"repo": "glessgroupfastapi", "sha": "ed23420000000000000000000000000000000000",
         "committed_at": local(1797800000), "subject": "Только трейлеры", "body": None},
    ]
    assert record_commits.parse_log("", "glessgroupfastapi") == []


def test_main(monkeypatch, capsys):
    calls = fake_git(monkeypatch, stdout=LOG)

    assert record_commits.main(["--repo", "glessgroup-local", "--path", "E:\\glessgroup-local"]) == 0

    command, kwargs = calls[0]
    assert command == ["git", "-C", "E:\\glessgroup-local", "log", "-n", "200",
                       "--format=%H%x1f%ct%x1f%s%x1f%b%x1e"]
    assert (kwargs["encoding"], kwargs["timeout"]) == ("utf-8", 30)
    assert "Записано коммитов: 3 (glessgroup-local)" in capsys.readouterr().out
    assert [(r["repo"], r["sha"][:7]) for r in dashboard_db.get_commits()] == [
        ("glessgroup-local", "ce85cff"), ("glessgroup-local", "734e117"), ("glessgroup-local", "ed23420")]


@pytest.mark.parametrize("argv", [
    ["--repo", "чужой", "--path", "."],
    ["--path", "."],
])
def test_main_bad_repo(monkeypatch, argv):
    calls = fake_git(monkeypatch, stdout=LOG)

    assert record_commits.main(argv) == 1
    assert calls == []


def test_main_git_failure(monkeypatch, capsys):
    fake_git(monkeypatch, returncode=128, stderr="fatal: not a git repository\n")

    assert record_commits.main(["--repo", "glessgroupfastapi", "--path", "."]) == 1

    captured = capsys.readouterr()
    assert "fatal: not a git repository" in captured.out
    assert "Traceback" not in captured.out + captured.err


@pytest.mark.parametrize("error", [FileNotFoundError("git"), subprocess.TimeoutExpired("git", 30)])
def test_main_git_not_started(monkeypatch, capsys, error):
    def run(*args, **kwargs):
        raise error

    monkeypatch.setattr(record_commits.subprocess, "run", run)

    assert record_commits.main(["--repo", "glessgroupfastapi", "--path", "."]) == 1
    assert type(error).__name__ in capsys.readouterr().out
