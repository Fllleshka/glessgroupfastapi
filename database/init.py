import database.models  # noqa: F401 - регистрация моделей

from database.engine import usersdatabaseengine
from database.engine import productsdatabaseengine
from database.engine import UsersBase
from database.engine import ProductsBase
from database.engine import balancesdatabaseengine, BalancesBase

# Инициализация таблиц и баз данных
def init_database() -> None:
    UsersBase.metadata.create_all(usersdatabaseengine)
    ProductsBase.metadata.create_all(productsdatabaseengine)
    BalancesBase.metadata.create_all(balancesdatabaseengine)

# Закрытия соединения при остановке приложения
def close_database() -> None:
    usersdatabaseengine.dispose()
    productsdatabaseengine.dispose()
    balancesdatabaseengine.dispose()