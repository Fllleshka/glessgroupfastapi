import importlib.util
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

# deploy/ — не пакет, а папка скриптов: модуль загружаем по пути
spec = importlib.util.spec_from_file_location("notify_pipeline", Path(__file__).resolve().parent.parent / "notify_pipeline.py")
notify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notify)

MOMENT = datetime(2026, 12, 14, 18, 20)
SUBJECT = "Фото: быстрая запись в папки 1–5 и имя учётки с сервера 215"
RUN_URL = "https://github.com/Fllleshka/glessgroupfastapi/actions/runs/1"
BASE = {"COMMIT_SHA": "efc2cae0123456789", "RUN_URL": RUN_URL}


def test_duration():
    assert [notify.duration(v) for v in (72, "48", "12.6", "", None, "x")] == ["1 мин 12 с", "48 с", "12 с", "", "", ""]


def test_short():
    assert notify.short("а" * 60) == "а" * 60
    assert notify.short("а" * 61) == "а" * 59 + "…"


def test_test_counts():
    assert notify.test_counts("437 passed, 1 warning in 5.63s") == "437 пройдено"
    assert notify.test_counts("2 failed, 435 passed, 1 skipped in 5s") == "2 упало, 435 пройдено, 1 пропущено"
    assert notify.test_counts("") == ""


def test_message_success():
    env = {**BASE, "TEST_RESULT": "success", "TEST_SUMMARY": "437 passed, 1 warning in 5.63s", "TEST_SECONDS": "72",
           "DEPLOY_RESULT": "success", "DEPLOY_OUTCOME": "ok", "DEPLOY_SECONDS": "48"}

    assert notify.pipeline_message(env, "2.1.1", SUBJECT, MOMENT) == (
        "✅ glessapi: деплой выполнен\n"
        "Версия 2.1.1 · efc2cae\n"
        "Фото: быстрая запись в папки 1–5 и имя учётки с сервера 215\n"
        "🧪 Тесты — 437 пройдено (1 мин 12 с)\n"
        "🚀 Деплой — /health ответил (48 с)\n"
        "14.12.2026 18:20")



# Строка покрытия в той же карточке: сразу после тестов, с порогом из .coveragerc
def test_message_success_with_coverage():
    env = {**BASE, "TEST_RESULT": "success", "TEST_SUMMARY": "448 passed in 5s", "TEST_SECONDS": "65",
           "TEST_COVERAGE": "93", "DEPLOY_RESULT": "success", "DEPLOY_OUTCOME": "ok", "DEPLOY_SECONDS": "40"}

    lines = notify.pipeline_message(env, "2.1.4", SUBJECT, MOMENT, 90).splitlines()

    assert lines[3:6] == ["🧪 Тесты — 448 пройдено (1 мин 5 с)",
                          "📊 Покрытие — 93% (минимум 90%)",
                          "🚀 Деплой — /health ответил (40 с)"]



# Все проверки зелёные: этапы по порядку — тесты, покрытие, ruff, PowerShell, деплой
def test_message_success_with_checks():
    env = {**BASE, "TEST_RESULT": "success", "TEST_SUMMARY": "448 passed in 5s", "TEST_SECONDS": "65",
           "TEST_COVERAGE": "93", "LINT_RESULT": "success", "PSLINT_RESULT": "success",
           "DEPLOY_RESULT": "success", "DEPLOY_OUTCOME": "ok", "DEPLOY_SECONDS": "40"}

    lines = notify.pipeline_message(env, "2.1.4", SUBJECT, MOMENT, 90).splitlines()

    assert lines[3:8] == ["🧪 Тесты — 448 пройдено (1 мин 5 с)",
                          "📊 Покрытие — 93% (минимум 90%)",
                          "🔎 Линтер ruff — без замечаний",
                          "🧩 Проверка PowerShell — без замечаний",
                          "🚀 Деплой — /health ответил (40 с)"]


# Линтер нашёл замечания — деплой пропущен, карточка «НЕ выполнен» с причиной
def test_message_lint_failed():
    env = {**BASE, "TEST_RESULT": "success", "TEST_SUMMARY": "448 passed in 5s", "TEST_SECONDS": "65",
           "LINT_RESULT": "failure", "PSLINT_RESULT": "success", "DEPLOY_RESULT": "skipped"}

    lines = notify.pipeline_message(env, "2.1.4", "Короткое", MOMENT).splitlines()

    assert lines[:5] == ["❌ glessapi: деплой НЕ выполнен", "efc2cae · Короткое",
                         "🧪 Тесты — ✅ 448 пройдено (1 мин 5 с)",
                         "🔎 Линтер ruff — ❌ есть замечания",
                         "🧩 Проверка PowerShell — ✅"]
    assert lines[5] == "🚀 Деплой — ⏭ не запускался"


# Отменили только проверку PowerShell (новый пуш) — «отменён», а не «НЕ выполнен»
def test_message_check_cancelled():
    env = {**BASE, "TEST_RESULT": "success", "LINT_RESULT": "success", "PSLINT_RESULT": "cancelled",
           "DEPLOY_RESULT": "skipped"}
    lines = notify.pipeline_message(env, None, SUBJECT, MOMENT).splitlines()
    assert lines[0] == "⚪ glessapi: деплой отменён"
    assert "🧩 Проверка PowerShell — ⚪ отменена" in lines


@pytest.mark.parametrize("result, success, expected", [
    ("success", True, "🔎 Линтер ruff — без замечаний"),
    ("success", False, "🔎 Линтер ruff — ✅"),
    ("failure", False, "🔎 Линтер ruff — ❌ есть замечания"),
    ("cancelled", False, "🔎 Линтер ruff — ⚪ отменена"),
    ("skipped", False, "🔎 Линтер ruff — ⏭ не запускалась"),
    ("непонятно", False, "🔎 Линтер ruff — ❌"),
    ("", False, ""),
    (None, True, ""),
])
def test_check_line(result, success, expected):
    assert notify.check_line({"LINT_RESULT": result}, "LINT_RESULT", "🔎", "Линтер ruff", success) == expected


@pytest.mark.parametrize("result, vulns, packages, expected", [
    ("success", "0", "", "🛡 Уязвимости — не найдены"),
    ("success", "3", "requests, jinja2", "🛡 Уязвимости — ⚠️ найдено 3: requests, jinja2"),
    ("success", "1", "", "🛡 Уязвимости — ⚠️ найдено 1"),
    ("success", "error", "", "🛡 Уязвимости — ⚠️ проверка не выполнилась"),
    ("success", "", "", "🛡 Уязвимости — ⚠️ проверка не выполнилась"),
    ("failure", "", "", "🛡 Уязвимости — ⚠️ проверка не выполнилась"),
    ("cancelled", "", "", "🛡 Уязвимости — ⚪ проверка отменена"),
    ("skipped", "", "", "🛡 Уязвимости — ⏭ не запускалась"),
    ("", "", "", ""),
    (None, "0", "", ""),
])
def test_audit_line(result, vulns, packages, expected):
    env = {"AUDIT_RESULT": result, "AUDIT_VULNS": vulns, "AUDIT_PACKAGES": packages}
    assert notify.audit_line(env) == expected


# Уязвимости не мешают деплою: карточка «выполнен», строка перед деплоем
def test_message_success_with_vulns():
    env = {**BASE, "TEST_RESULT": "success", "TEST_SUMMARY": "448 passed in 5s", "TEST_SECONDS": "65",
           "LINT_RESULT": "success", "PSLINT_RESULT": "success",
           "AUDIT_RESULT": "success", "AUDIT_VULNS": "2", "AUDIT_PACKAGES": "requests",
           "DEPLOY_RESULT": "success", "DEPLOY_OUTCOME": "ok", "DEPLOY_SECONDS": "40"}

    lines = notify.pipeline_message(env, "2.1.4", SUBJECT, MOMENT).splitlines()

    assert lines[0] == "✅ glessapi: деплой выполнен"
    assert lines[-3:-1] == ["🛡 Уязвимости — ⚠️ найдено 2: requests", "🚀 Деплой — /health ответил (40 с)"]

@pytest.mark.parametrize("coverage, minimum, expected", [
    ("93", 90, "📊 Покрытие — 93% (минимум 90%)"),
    ("90", 90, "📊 Покрытие — 90% (минимум 90%)"),
    ("88", 90, "📊 Покрытие — ❌ 88% (минимум 90%)"),
    ("93", None, "📊 Покрытие — 93%"),
    (" 91 ", 90, "📊 Покрытие — 91% (минимум 90%)"),
    ("", 90, ""),
    (None, 90, ""),
    ("abc", 90, ""),
])
def test_coverage_line(coverage, minimum, expected):
    assert notify.coverage_line({"TEST_COVERAGE": coverage}, minimum) == expected


@pytest.mark.parametrize("content, expected", [
    ("[report]\nskip_empty = true\nfail_under = 90\n", 90),
    ("[report]\nfail_under = 90.5\n", 90),
    ("[report]\nskip_empty = true\n", None),
    ("[run]\nsource = .\n", None),
    ("[report]\nfail_under = abc\n", None),
])
def test_coverage_minimum(tmp_path, content, expected):
    path = tmp_path / ".coveragerc"
    path.write_text(content, encoding="utf-8")
    assert notify.coverage_minimum(path) == expected


def test_coverage_minimum_no_file(tmp_path):
    assert notify.coverage_minimum(tmp_path / "nope.cfg") is None

def test_message_rollback():
    env = {**BASE, "TEST_RESULT": "success", "TEST_SUMMARY": "437 passed in 5s", "TEST_SECONDS": "70",
           "DEPLOY_RESULT": "failure", "DEPLOY_OUTCOME": "rollback", "DEPLOY_PREVIOUS": "4be4300abcdef"}

    assert notify.pipeline_message(env, "2.1.1", SUBJECT, MOMENT) == (
        "❌ glessapi: деплой НЕ выполнен\n"
        "efc2cae · Фото: быстрая запись в папки 1–5 и имя учётки с сервера 215\n"
        "🧪 Тесты — ✅ 437 пройдено (1 мин 10 с)\n"
        "🚀 Деплой — ❌ новая версия не ответила, откат на 4be4300\n"
        f"{RUN_URL}\n"
        "14.12.2026 18:20")


def test_message_tests_failed():
    env = {**BASE, "TEST_RESULT": "failure", "TEST_SUMMARY": "2 failed, 435 passed in 6s", "TEST_SECONDS": "75",
           "DEPLOY_RESULT": "skipped"}

    text = notify.pipeline_message(env, "2.1.1", "Короткое", MOMENT)

    assert text.splitlines()[:4] == ["❌ glessapi: деплой НЕ выполнен", "efc2cae · Короткое",
                                     "🧪 Тесты — ❌ 2 упало, 435 пройдено (1 мин 15 с)",
                                     "🚀 Деплой — ⏭ не запускался"]


@pytest.mark.parametrize("outcome, detail, line", [
    ("rollback_failed", "", "🚀 Деплой — ❌ сервис не отвечает и после отката на 4be4300"),
    ("error", "pip install не удался", "🚀 Деплой — ❌ pip install не удался"),
    ("tasks_failed", "Отказано в доступе",
     "🚀 Деплой — ❌ код обновлён, /health ответил, но задачи Планировщика не обновлены: Отказано в доступе"),
    ("", "", "🚀 Деплой — ❌ подробности по ссылке"),
])
def test_message_deploy_errors(outcome, detail, line):
    env = {**BASE, "TEST_RESULT": "success", "DEPLOY_RESULT": "failure", "DEPLOY_OUTCOME": outcome,
           "DEPLOY_DETAIL": detail, "DEPLOY_PREVIOUS": "4be4300abcdef"}
    assert line in notify.pipeline_message(env, None, SUBJECT, MOMENT).splitlines()


# Тесты отменили (новый пуш) — не «НЕ выполнен», а «отменён»
def test_message_cancelled():
    env = {**BASE, "TEST_RESULT": "cancelled", "DEPLOY_RESULT": "skipped"}
    lines = notify.pipeline_message(env, None, SUBJECT, MOMENT).splitlines()
    assert lines[0] == "⚪ glessapi: деплой отменён"
    assert lines[2] == "🧪 Тесты — ⚪"


def test_read_env_and_recipients(tmp_path):
    path = tmp_path / ".env"
    path.write_text('\ufeffTELEGRAMBOTKEY="abc"\n# комментарий\nADMINTELEGRAMID=111\n'
                    "USER_FLEISNER_TELEGRAMID=222\nUSER_KIREEV_TELEGRAMID=333\n", encoding="utf-8")
    config = notify.read_env(path)
    assert config["TELEGRAMBOTKEY"] == "abc"
    assert notify.recipients(config) == ["111", "222"]
    assert notify.recipients({"ADMINTELEGRAMID": "111", "USER_FLEISNER_TELEGRAMID": "111"}) == ["111"]


def test_app_version_from_deploy(tmp_path):
    assert notify.app_version({"DEPLOY_VERSION": "2.2.253"}, tmp_path / "missing.py") == "2.2.253"


# Деплой версию не передал — берём базу из version.py (файл может быть с BOM)
@pytest.mark.parametrize("env, encoding", [({}, "utf-8"), ({"DEPLOY_VERSION": ""}, "utf-8-sig")])
def test_app_version_base(tmp_path, env, encoding):
    (tmp_path / "version.py").write_text('VERSION_BASE = "2.2"\n', encoding=encoding)
    assert notify.app_version(env, tmp_path / "version.py") == "2.2"


def test_app_version_no_file(tmp_path):
    assert notify.app_version({}, tmp_path / "missing.py") is None
    (tmp_path / "version.py").write_text("x = 1\n", encoding="utf-8")
    assert notify.app_version({}, tmp_path / "version.py") is None


# Отправка: обоим получателям через прокси; ошибка одного не мешает другому и не роняет скрипт
def test_main_sends(monkeypatch, tmp_path, capsys):
    env_file = tmp_path / ".env"
    env_file.write_text("TELEGRAMBOTKEY=secret-token\nADMINTELEGRAMID=1111\nUSER_FLEISNER_TELEGRAMID=2222\n"
                        "TELEGRAMPROXY=socks5h://127.0.0.1:7890\n", encoding="utf-8")
    monkeypatch.setattr(notify, "ENV_FILE", env_file)
    monkeypatch.setattr(notify, "commit_subject", lambda: SUBJECT)
    for key in ("TEST_RESULT", "DEPLOY_RESULT"):
        monkeypatch.setenv(key, "success")
    sent = []

    def fake_post(url, json, proxies, timeout):
        sent.append((json["chat_id"], proxies))
        if json["chat_id"] == "1111":
            raise ConnectionError(url)
        return SimpleNamespace(raise_for_status=lambda: None)

    monkeypatch.setattr(notify.requests, "post", fake_post)

    assert notify.main() == 0
    assert [chat for chat, _ in sent] == ["1111", "2222"]
    assert sent[1][1] == {"https": "socks5h://127.0.0.1:7890", "http": "socks5h://127.0.0.1:7890"}
    assert "secret-token" not in capsys.readouterr().out
