# Запись коммитов рабочей копии на сервере в базу дашборда (лента на local.gless.group).
# Запуск из папки E:\\glessgroupfastapi:
#   .venv\\Scripts\\python.exe -m deploy.record_commits --repo glessgroupfastapi --path E:\\glessgroupfastapi
import argparse
import subprocess
import sys
from datetime import datetime

from database.dashboard_db import init_dashboard_db, save_commits

# Репозитории, которые развёрнуты на сервере
REPOS = ("glessgroupfastapi", "glessgroup-local")
# Поля разделены \x1f, записи — \x1e: таких символов в тексте коммитов не бывает
LOG_FORMAT = "%H%x1f%ct%x1f%s%x1f%b%x1e"
# Служебные строки в конце сообщения, на дашборде они не нужны
TRAILERS = ("co-authored-by:", "claude-session:")


# Функция очистки тела коммита от служебных строк; пустое тело — None
def clean_body(body: str) -> str | None:
    lines = [line for line in body.strip().splitlines() if not line.strip().lower().startswith(TRAILERS)]
    return "\n".join(lines).strip() or None


# Функция разбора вывода git log в строки для таблицы commits (sha — полный, сокращает API)
def parse_log(text: str, repo: str) -> list[dict]:
    rows = []
    for record in text.split("\x1e"):
        # Только переводы строк: strip() без аргументов срезал бы и разделитель \x1f
        record = record.strip("\r\n")
        if not record:
            continue
        sha, timestamp, subject, body = record.split("\x1f", 3)
        rows.append({
            "repo": repo,
            "sha": sha,
            # Местное время сервера (Омск), без часового пояса — как во всей базе дашборда
            "committed_at": datetime.fromtimestamp(int(timestamp)).isoformat(timespec="seconds"),
            "subject": subject,
            "body": clean_body(body),
        })
    return rows


# Функция получения вывода git log рабочей копии; ненулевой код git — RuntimeError
def read_log(path: str, limit: int) -> str:
    result = subprocess.run(["git", "-C", path, "log", "-n", str(limit), f"--format={LOG_FORMAT}"],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    if result.returncode != 0:
        raise RuntimeError(f"git log завершился с кодом {result.returncode}: {result.stderr.strip()}")
    return result.stdout


# Функция разбора аргументов и записи коммитов; возвращает код выхода 0 или 1
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="deploy.record_commits", description="Коммиты для дашборда")
    parser.add_argument("--repo", required=True, choices=REPOS)
    parser.add_argument("--path", required=True, help="рабочая копия репозитория")
    parser.add_argument("--limit", type=int, default=200)
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 1
    try:
        rows = parse_log(read_log(args.path, args.limit), args.repo)
        init_dashboard_db()
        save_commits(args.repo, rows)
    except Exception as e:
        print(f"Коммиты не записаны ({args.repo}): {type(e).__name__}: {e}")
        return 1
    print(f"Записано коммитов: {len(rows)} ({args.repo})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
