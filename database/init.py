import logging

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

import database.models  # noqa: F401 - регистрация моделей

from database.engine import usersdatabaseengine
from database.engine import productsdatabaseengine
from database.engine import UsersBase
from database.engine import ProductsBase
from database.engine import balancesdatabaseengine, BalancesBase

logger = logging.getLogger(__name__)

# Колонки, добавленные в products после создания базы: имя → тип для ALTER TABLE
PRODUCTS_NEW_COLUMNS = {"first_seen_at": "DATE"}


# create_all не добавляет колонки в существующие таблицы — добавляем недостающие сами.
# Нет таблицы — ничего не делает. Возвращает имена добавленных колонок
def ensure_columns(engine: Engine, table: str, columns: dict[str, str]) -> list[str]:
    inspector = inspect(engine)
    if not inspector.has_table(table):
        return []
    existing = {column["name"] for column in inspector.get_columns(table)}
    added = [name for name in columns if name not in existing]
    with engine.begin() as connection:
        for name in added:
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {columns[name]}"))
    return added


# Инициализация таблиц и баз данных
def init_database() -> None:
    UsersBase.metadata.create_all(usersdatabaseengine)
    ProductsBase.metadata.create_all(productsdatabaseengine)
    added = ensure_columns(productsdatabaseengine, "products", PRODUCTS_NEW_COLUMNS)
    if added:
        logger.info(f"В таблицу products добавлены колонки: {', '.join(added)}")
    BalancesBase.metadata.create_all(balancesdatabaseengine)

# Закрытия соединения при остановке приложения
def close_database() -> None:
    usersdatabaseengine.dispose()
    productsdatabaseengine.dispose()
    balancesdatabaseengine.dispose()