"""Уведомление о пайплайне в Telegram: тесты, деплой, итог.

Запускается последним шагом deploy.yml на сервере (self-hosted раннер), даже если тесты или деплой упали.
Результаты шагов приходят из переменных окружения (их задаёт deploy.yml), токен бота и получатели —
из .env приложения: ADMINTELEGRAMID (рабочий аккаунт) и USER_FLEISNER_TELEGRAMID (личный).
Telegram — через прокси TELEGRAMPROXY (mihomo). Ошибка отправки не роняет пайплайн.
"""
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import requests

ENV_FILE = Path(os.environ.get("APP_ENV_FILE", r"E:\glessgroupfastapi\.env"))
RECIPIENT_KEYS = ("ADMINTELEGRAMID", "USER_FLEISNER_TELEGRAMID")
SUBJECT_LIMIT = 60

# Итоги pytest -q: «2 failed, 435 passed, 1 warning in 5.63s»
COUNT_WORDS = {"failed": "упало", "error": "ошибок", "errors": "ошибок", "passed": "пройдено", "skipped": "пропущено"}


# Длительность: 72 → «1 мин 12 с», 48 → «48 с»; пусто или не число → ""
def duration(seconds) -> str:
    try:
        total = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    minutes, rest = divmod(total, 60)
    return f"{minutes} мин {rest} с" if minutes else f"{rest} с"


# «2 failed, 435 passed, 1 warning in 5.63s» → «2 упало, 435 пройдено»
def test_counts(summary: str | None) -> str:
    parts = [f"{count} {COUNT_WORDS[word]}" for count, word in re.findall(r"(\d+) (\w+)", summary or "")
             if word in COUNT_WORDS]
    return ", ".join(parts)


def short(text: str, limit: int = SUBJECT_LIMIT) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def with_time(text: str, seconds) -> str:
    spent = duration(seconds)
    return f"{text} ({spent})" if spent and text else text or spent


# Строка тестов. success — весь пайплайн зелёный: тогда без значка
def tests_line(env: dict, success: bool) -> str:
    counts = with_time(test_counts(env.get("TEST_SUMMARY")), env.get("TEST_SECONDS"))
    if success:
        return f"🧪 Тесты — {counts}"
    icon = {"success": "✅", "cancelled": "⚪"}.get(env.get("TEST_RESULT"), "❌")
    return f"🧪 Тесты — {icon} {counts}".rstrip()


def deploy_line(env: dict, success: bool) -> str:
    result, outcome = env.get("DEPLOY_RESULT"), env.get("DEPLOY_OUTCOME")
    previous = (env.get("DEPLOY_PREVIOUS") or "")[:7]
    if success:
        return f"🚀 Деплой — {with_time('/health ответил', env.get('DEPLOY_SECONDS'))}"
    if result == "skipped":
        return "🚀 Деплой — ⏭ не запускался"
    if result == "cancelled":
        return "🚀 Деплой — ⚪ отменён"
    if outcome == "ok":
        return "🚀 Деплой — ✅"
    if outcome == "tasks_failed":
        detail = f": {env['DEPLOY_DETAIL']}" if env.get("DEPLOY_DETAIL") else ""
        return f"🚀 Деплой — ❌ код обновлён, /health ответил, но задачи Планировщика не обновлены{detail}"
    if outcome == "rollback":
        return f"🚀 Деплой — ❌ новая версия не ответила, откат на {previous}"
    if outcome == "rollback_failed":
        return f"🚀 Деплой — ❌ сервис не отвечает и после отката на {previous}"
    if outcome == "error" and env.get("DEPLOY_DETAIL"):
        return f"🚀 Деплой — ❌ {env['DEPLOY_DETAIL']}"
    return "🚀 Деплой — ❌ подробности по ссылке"


# Сообщение о пайплайне (вариант Б: по этапам)
def pipeline_message(env: dict, version: str | None, subject: str, moment: datetime) -> str:
    sha = (env.get("COMMIT_SHA") or "")[:7]
    success = env.get("TEST_RESULT") == "success" and env.get("DEPLOY_RESULT") == "success"
    stamp = moment.strftime("%d.%m.%Y %H:%M")
    if success:
        head = f"Версия {version} · {sha}" if version else sha
        lines = ["✅ glessapi: деплой выполнен", head, subject]
        lines += [tests_line(env, True), deploy_line(env, True), stamp]
        return "\n".join(line for line in lines if line)
    cancelled = "cancelled" in (env.get("TEST_RESULT"), env.get("DEPLOY_RESULT"))
    failed = "failure" in (env.get("TEST_RESULT"), env.get("DEPLOY_RESULT"))
    header = "⚪ glessapi: деплой отменён" if cancelled and not failed else "❌ glessapi: деплой НЕ выполнен"
    lines = [header, f"{sha} · {short(subject)}" if subject else sha,
             tests_line(env, False), deploy_line(env, False), env.get("RUN_URL", ""), stamp]
    return "\n".join(line for line in lines if line)


# .env: KEY=VALUE, кавычки по краям убираются. Значения не печатаем — там токены
def read_env(path: Path) -> dict[str, str]:
    result = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        result[key.strip()] = value.strip().strip('"').strip("'")
    return result


# Версия из main.py: version="2.1.1"
def app_version(main_file: Path) -> str | None:
    try:
        found = re.search(r'version\s*=\s*"([^"]+)"', main_file.read_text(encoding="utf-8-sig"))
    except OSError:
        return None
    return found.group(1) if found else None


def commit_subject() -> str:
    try:
        return subprocess.run(["git", "log", "-1", "--format=%s"], capture_output=True, text=True,
                              encoding="utf-8", timeout=10).stdout.strip()
    except Exception:
        return ""


def recipients(config: dict[str, str]) -> list[str]:
    result = []
    for key in RECIPIENT_KEYS:
        value = config.get(key, "").strip()
        if value and value not in result:
            result.append(value)
    return result


def send(token: str, chat_id: str, text: str, proxy: str | None) -> None:
    proxies = {"https": proxy, "http": proxy} if proxy else None
    response = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                             json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
                             proxies=proxies, timeout=20)
    response.raise_for_status()


def main() -> int:
    text = pipeline_message(dict(os.environ), app_version(Path("main.py")), commit_subject(), datetime.now())
    try:
        config = read_env(ENV_FILE)
    except OSError as e:
        print(f"Не удалось прочитать .env: {type(e).__name__}")
        return 0
    token = config.get("TELEGRAMBOTKEY")
    if not token:
        print("В .env нет TELEGRAMBOTKEY — уведомление не отправлено")
        return 0
    for chat_id in recipients(config):
        try:
            send(token, chat_id, text, config.get("TELEGRAMPROXY") or None)
            print(f"Уведомление отправлено ({chat_id[-4:]})")
        except Exception as e:
            # Текст исключения не печатаем: в адресе запроса токен бота
            print(f"Не удалось отправить уведомление ({chat_id[-4:]}): {type(e).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
