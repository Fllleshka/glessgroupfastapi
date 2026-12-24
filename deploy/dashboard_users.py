# Пользователи дашборда. Запуск из папки проекта на сервере:
#   E:\\glessgroupfastapi\\.venv\\Scripts\\python.exe -m deploy.dashboard_users add|remove|list|logout [логин]
import argparse
import sqlite3
import sys
from datetime import datetime
from getpass import getpass

from database.dashboard_db import init_dashboard_db
from services.auth import create_user, delete_user, delete_user_sessions, list_users, normalize_login


# Функция добавления пользователя: пароль вводится дважды и не передаётся аргументом
def add(login: str) -> int:
    login = normalize_login(login)
    if any(user["login"] == login for user in list_users()):
        print(f"Пользователь {login} уже есть")
        return 1
    password = getpass("Пароль: ")
    if password != getpass("Пароль ещё раз: "):
        print("Пароли не совпадают")
        return 1
    try:
        create_user(login, password)
    except ValueError as e:
        print(e)
        return 1
    print(f"Пользователь {login} добавлен")
    return 0


# Функция удаления пользователя
def remove(login: str) -> int:
    if not delete_user(login):
        print(f"Пользователя {normalize_login(login)} нет")
        return 1
    print(f"Пользователь {normalize_login(login)} удалён")
    return 0


# Функция вывода списка пользователей
def show() -> int:
    now = datetime.now()
    users = list_users(now)
    if not users:
        print("Пользователей нет")
    for user in users:
        locked = user["locked_until"]
        if locked and datetime.fromisoformat(locked) > now:
            locked_text = locked[:19].replace("T", " ")
        else:
            locked_text = "нет"
        created = user["created_at"][:19].replace("T", " ")
        print(f"{user['login']} | создан: {created} | заблокирован до: {locked_text} | "
              f"сессий: {user['sessions']}")
    return 0


# Функция завершения всех сессий пользователя
def logout(login: str) -> int:
    count = delete_user_sessions(login)
    if count is None:
        print(f"Пользователя {normalize_login(login)} нет")
        return 1
    print(f"Завершено сессий: {count}")
    return 0


# Функция разбора аргументов и запуска команды; возвращает код выхода 0 или 1
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="deploy.dashboard_users", description="Пользователи дашборда")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in [("add", "добавить"), ("remove", "удалить"), ("logout", "завершить все сессии")]:
        commands.add_parser(name, help=text).add_argument("login")
    commands.add_parser("list", help="список")
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 1

    try:
        init_dashboard_db()
        if args.command == "list":
            return show()
        return {"add": add, "remove": remove, "logout": logout}[args.command](args.login)
    except sqlite3.Error as e:
        print(f"Ошибка базы дашборда: {e}")
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nОтменено")
        return 1


if __name__ == "__main__":
    sys.exit(main())
