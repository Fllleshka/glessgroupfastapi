# Библиотека для логирования
import logging
# Библиотека для работы с SQLite
import sqlite3
# Библиотека для гарантированного закрытия соединений
from contextlib import closing
from datetime import datetime, timedelta

from database.engine import databasedir

# Объявление логгера
logger = logging.getLogger(__name__)

# Путь к базе дашборда (читается при каждом вызове, чтобы тесты могли его подменить)
dashboarddata = databasedir / "dashboard.db"

# Схема базы дашборда
_SCHEMA = """
CREATE TABLE IF NOT EXISTS task_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_name TEXT NOT NULL,
    schedule_time TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK(status IN ('ok','error')),
    details TEXT,
    error_message TEXT
);
CREATE INDEX IF NOT EXISTS idx_task_runs_name ON task_runs(task_name, started_at DESC);

CREATE TABLE IF NOT EXISTS pricelist_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    positions INTEGER,
    updated_at TEXT NOT NULL,
    status TEXT NOT NULL,
    details TEXT,
    recorded_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS night_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    check_name TEXT NOT NULL,
    status TEXT NOT NULL,
    age_hours REAL,
    checked_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS dashboard_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    login TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until TEXT
);

CREATE TABLE IF NOT EXISTS dashboard_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT UNIQUE NOT NULL,
    user_id INTEGER NOT NULL REFERENCES dashboard_users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS commits (
    repo TEXT NOT NULL,
    sha TEXT NOT NULL,
    committed_at TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT,
    PRIMARY KEY (repo, sha)
);
"""


# Функция создания таблиц и индексов, если их ещё нет (вызывается при старте приложения)
def init_dashboard_db() -> None:
    dashboarddata.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(dashboarddata)) as conn:
        conn.executescript(_SCHEMA)
        conn.commit()


# Функция записи результата одного запуска задачи в task_runs
def log_task_run(
    task_name: str,
    schedule_time: str,
    started_at: str,
    finished_at: str | None,
    status: str,
    details: str | None,
    error_message: str | None = None,
) -> None:
    try:
        with closing(sqlite3.connect(dashboarddata)) as conn:
            conn.execute(
                "INSERT INTO task_runs "
                "(task_name, schedule_time, started_at, finished_at, status, details, error_message) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (task_name, schedule_time, started_at, finished_at, status, details, error_message),
            )
            conn.commit()
    except sqlite3.Error:
        logger.warning(f"Не удалось записать запуск задачи «{task_name}» в базу дашборда", exc_info=True)


# Функция записи запуска ручки по расписанию: finished_at — момент вызова
def log_run(task_name: str, schedule_time: str, started: str, status: str,
            details: str | None = None, error_message: str | None = None) -> None:
    log_task_run(
        task_name=task_name,
        schedule_time=schedule_time,
        started_at=started,
        finished_at=datetime.now().isoformat(),
        status=status,
        details=details,
        error_message=error_message,
    )


# Функция записи состояния прайс-листа площадки в pricelist_status
def log_pricelist(
    platform: str,
    positions: int | None,
    updated_at: str,
    status: str,
    details: str | None = None,
) -> None:
    try:
        with closing(sqlite3.connect(dashboarddata)) as conn:
            conn.execute(
                "INSERT INTO pricelist_status (platform, positions, updated_at, status, details) "
                "VALUES (?, ?, ?, ?, ?)",
                (platform, positions, updated_at, status, details),
            )
            conn.commit()
    except sqlite3.Error:
        logger.warning(f"Не удалось записать состояние прайс-листа «{platform}» в базу дашборда", exc_info=True)


# Функция записи результата ночной проверки в night_checks
# checked_at: общее время пакета; если не задано, подставляется значение по умолчанию из таблицы
def log_night_check(
    check_name: str,
    status: str,
    age_hours: float | None,
    checked_at: str | None = None,
) -> None:
    try:
        with closing(sqlite3.connect(dashboarddata)) as conn:
            if checked_at is None:
                conn.execute(
                    "INSERT INTO night_checks (check_name, status, age_hours) VALUES (?, ?, ?)",
                    (check_name, status, age_hours),
                )
            else:
                conn.execute(
                    "INSERT INTO night_checks (check_name, status, age_hours, checked_at) VALUES (?, ?, ?, ?)",
                    (check_name, status, age_hours, checked_at),
                )
            conn.commit()
    except sqlite3.Error:
        logger.warning(f"Не удалось записать ночную проверку «{check_name}» в базу дашборда", exc_info=True)


# Функция выполнения выборки: возвращает строки как список словарей
def _select(sql: str, params: tuple = ()) -> list[dict]:
    with closing(sqlite3.connect(dashboarddata)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


# Функция получения последнего запуска каждой задачи, по возрастанию schedule_time
def get_latest_task_runs() -> list[dict]:
    return _select(
        "SELECT * FROM task_runs "
        "WHERE id IN (SELECT MAX(id) FROM task_runs GROUP BY task_name) "
        "ORDER BY schedule_time ASC"
    )


# Функция получения последней записи по каждой площадке
def get_latest_pricelists() -> list[dict]:
    return _select(
        "SELECT * FROM pricelist_status "
        "WHERE id IN (SELECT MAX(id) FROM pricelist_status GROUP BY platform) "
        "ORDER BY platform ASC"
    )


# Функция получения последнего пакета ночных проверок (все записи с самым свежим checked_at)
def get_latest_night_checks() -> list[dict]:
    return _select(
        "SELECT * FROM night_checks "
        "WHERE checked_at = (SELECT MAX(checked_at) FROM night_checks) "
        "ORDER BY id ASC"
    )


# Функция получения истории запусков задачи за последние days дней, от новых к старым
def get_task_history(task_name: str, days: int = 7) -> list[dict]:
    since = (datetime.now() - timedelta(days=days)).isoformat()
    return _select(
        "SELECT * FROM task_runs "
        "WHERE task_name = ? AND started_at >= ? "
        "ORDER BY started_at DESC",
        (task_name, since),
    )


# ---------- Коммиты развёрнутых репозиториев ----------


# Функция записи коммитов репозитория одной транзакцией (повторная запись того же sha обновляет строку).
# Ошибки sqlite не глушатся: о них сообщает deploy/record_commits.py
def save_commits(repo: str, rows: list[dict]) -> None:
    with closing(sqlite3.connect(dashboarddata)) as conn:
        with conn:
            conn.executemany(
                "INSERT OR REPLACE INTO commits (repo, sha, committed_at, subject, body) VALUES (?, ?, ?, ?, ?)",
                [(repo, row["sha"], row["committed_at"], row["subject"], row["body"]) for row in rows],
            )


# Функция получения последних коммитов обоих репозиториев, от новых к старым.
# При равном времени сохраняется порядок записи, то есть порядок git log
def get_commits(limit: int = 100) -> list[dict]:
    return _select("SELECT * FROM commits ORDER BY committed_at DESC, rowid ASC LIMIT ?", (limit,))


# Функция подсчёта коммитов начиная с момента since_iso (включительно)
def count_commits_since(since_iso: str) -> int:
    return _select("SELECT COUNT(*) AS total FROM commits WHERE committed_at >= ?", (since_iso,))[0]["total"]


# ---------- Вход на дашборд: пользователи и сессии ----------
# В отличие от log_*, ошибки sqlite здесь не глушатся: сбой базы должен закрывать доступ, а не открывать


# Функция выполнения изменяющего запроса: возвращает число затронутых строк
def _execute(sql: str, params: tuple = ()) -> int:
    with closing(sqlite3.connect(dashboarddata)) as conn:
        # Без этого SQLite не выполняет ON DELETE CASCADE
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            return conn.execute(sql, params).rowcount


# Функция добавления пользователя (занятый логин — sqlite3.IntegrityError)
def insert_user(login: str, password_hash: str, created_at: str) -> None:
    _execute("INSERT INTO dashboard_users (login, password_hash, created_at) VALUES (?, ?, ?)",
             (login, password_hash, created_at))


# Функция поиска пользователя по логину
def get_user(login: str) -> dict | None:
    rows = _select("SELECT * FROM dashboard_users WHERE login = ?", (login,))
    return rows[0] if rows else None


# Функция списка пользователей с числом действующих на момент now сессий (без хэшей паролей)
def get_users(now: str) -> list[dict]:
    return _select(
        "SELECT u.id, u.login, u.created_at, u.failed_attempts, u.locked_until, COUNT(s.id) AS sessions "
        "FROM dashboard_users u "
        "LEFT JOIN dashboard_sessions s ON s.user_id = u.id AND s.expires_at > ? "
        "GROUP BY u.id ORDER BY u.login",
        (now,),
    )


# Функция удаления пользователя вместе с его сессиями; False — такого нет
def remove_user(login: str) -> bool:
    return _execute("DELETE FROM dashboard_users WHERE login = ?", (login,)) > 0


# Функция записи счётчика неудачных входов и времени окончания блокировки
def set_login_state(user_id: int, failed_attempts: int, locked_until: str | None) -> None:
    _execute("UPDATE dashboard_users SET failed_attempts = ?, locked_until = ? WHERE id = ?",
             (failed_attempts, locked_until, user_id))


# Функция добавления сессии
def insert_session(token_hash: str, user_id: int, created_at: str, expires_at: str) -> None:
    _execute("INSERT INTO dashboard_sessions (token_hash, user_id, created_at, expires_at, last_seen_at) "
             "VALUES (?, ?, ?, ?, ?)", (token_hash, user_id, created_at, expires_at, created_at))


# Функция поиска сессии по хэшу токена вместе с логином владельца
def get_session(token_hash: str) -> dict | None:
    rows = _select(
        "SELECT s.user_id, s.expires_at, u.login FROM dashboard_sessions s "
        "JOIN dashboard_users u ON u.id = s.user_id WHERE s.token_hash = ?",
        (token_hash,),
    )
    return rows[0] if rows else None


# Функция обновления времени последнего обращения
def touch_session(token_hash: str, last_seen_at: str) -> None:
    _execute("UPDATE dashboard_sessions SET last_seen_at = ? WHERE token_hash = ?", (last_seen_at, token_hash))


# Функция удаления одной сессии
def remove_session(token_hash: str) -> None:
    _execute("DELETE FROM dashboard_sessions WHERE token_hash = ?", (token_hash,))


# Функция удаления всех сессий пользователя; возвращает их число
def remove_user_sessions(user_id: int) -> int:
    return _execute("DELETE FROM dashboard_sessions WHERE user_id = ?", (user_id,))
