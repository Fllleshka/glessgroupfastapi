# Вход на дашборд: пароли, блокировка после неудачных попыток и сессии. Без FastAPI
import base64
import hashlib
import hmac
import secrets
import threading
from datetime import datetime, timedelta
from typing import NamedTuple

from database import dashboard_db

SESSION_DAYS = 180
MAX_FAILED = 5
LOCK_MINUTES = 15
COOKIE_NAME = "gg_session"
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256
MAX_LOGIN_LENGTH = 64

# Параметры scrypt: около 16 МБ памяти на одну проверку
SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64

# Проверки пароля идут по одной: иначе пачка одновременных запросов перебирает пароли
# быстрее, чем растёт счётчик неудач (под IIS сервис работает одним процессом)
_auth_lock = threading.Lock()


class User(NamedTuple):
    id: int
    login: str


class AuthResult(NamedTuple):
    user: User | None
    # True — именно эта попытка заблокировала учётную запись
    just_locked: bool = False


# Функция приведения логина к виду, в котором он хранится
def normalize_login(login: str) -> str:
    return login.strip().lower()


# Функция вычисления scrypt
def _scrypt(password: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=dklen)


# Функция хэширования пароля: scrypt$n$r$p$соль$хэш
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P, SCRYPT_DKLEN)
    return "$".join(["scrypt", str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P),
                     base64.b64encode(salt).decode("ascii"), base64.b64encode(digest).decode("ascii")])


# Функция проверки пароля по сохранённой строке; испорченная строка — отказ
def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if algorithm != "scrypt":
            return False
        expected = base64.b64decode(hash_b64, validate=True)
        actual = _scrypt(password, base64.b64decode(salt_b64, validate=True),
                         int(n), int(r), int(p), len(expected))
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)


# Хэш для несуществующего логина: ответ занимает столько же времени, сколько для настоящего
DUMMY_HASH = hash_password(secrets.token_urlsafe(32))


# Функция создания пользователя; ValueError — не подходит логин или пароль
def create_user(login: str, password: str, now: datetime | None = None) -> None:
    login = normalize_login(login)
    if not login or len(login) > MAX_LOGIN_LENGTH:
        raise ValueError(f"Логин должен быть от 1 до {MAX_LOGIN_LENGTH} символов")
    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        raise ValueError(f"Пароль должен быть от {MIN_PASSWORD_LENGTH} до {MAX_PASSWORD_LENGTH} символов")
    moment = now or datetime.now()
    dashboard_db.insert_user(login, hash_password(password), moment.isoformat())


# Функция удаления пользователя; False — такого нет
def delete_user(login: str) -> bool:
    return dashboard_db.remove_user(normalize_login(login))


# Функция списка пользователей
def list_users(now: datetime | None = None) -> list[dict]:
    return dashboard_db.get_users((now or datetime.now()).isoformat())


# Функция проверки логина и пароля с учётом блокировки
def authenticate(login: str, password: str, now: datetime) -> AuthResult:
    with _auth_lock:
        user = dashboard_db.get_user(normalize_login(login))
        if user is None:
            verify_password(password, DUMMY_HASH)
            return AuthResult(None)

        failed = user["failed_attempts"]
        if user["locked_until"] is not None:
            if datetime.fromisoformat(user["locked_until"]) > now:
                # Пароль не проверяем; холостая проверка — чтобы блокировка не выдавала себя временем
                verify_password(password, DUMMY_HASH)
                return AuthResult(None)
            # Блокировка истекла — снова даём все попытки
            failed = 0

        if not verify_password(password, user["password_hash"]):
            failed += 1
            just_locked = failed >= MAX_FAILED
            locked_until = (now + timedelta(minutes=LOCK_MINUTES)).isoformat() if just_locked else None
            dashboard_db.set_login_state(user["id"], failed, locked_until)
            return AuthResult(None, just_locked)

        dashboard_db.set_login_state(user["id"], 0, None)
        return AuthResult(User(user["id"], user["login"]))


# Функция получения хэша токена: в базе хранится только он
def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# Функция создания сессии; возвращает токен для cookie
def create_session(user_id: int, now: datetime) -> str:
    token = secrets.token_urlsafe(32)
    dashboard_db.insert_session(_token_hash(token), user_id, now.isoformat(),
                                (now + timedelta(days=SESSION_DAYS)).isoformat())
    return token


# Функция поиска пользователя по токену; просроченная сессия удаляется
def session_user(token: str, now: datetime) -> User | None:
    token_hash = _token_hash(token)
    session = dashboard_db.get_session(token_hash)
    if session is None:
        return None
    if datetime.fromisoformat(session["expires_at"]) <= now:
        dashboard_db.remove_session(token_hash)
        return None
    dashboard_db.touch_session(token_hash, now.isoformat())
    return User(session["user_id"], session["login"])


# Функция удаления сессии по токену (выход)
def delete_session(token: str) -> None:
    dashboard_db.remove_session(_token_hash(token))


# Функция удаления всех сессий пользователя; None — такого пользователя нет
def delete_user_sessions(login: str) -> int | None:
    user = dashboard_db.get_user(normalize_login(login))
    if user is None:
        return None
    return dashboard_db.remove_user_sessions(user["id"])
