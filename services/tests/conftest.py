import pytest

from sqlalchemy.orm import Session
from sqlalchemy import create_engine

from database.engine import ProductsBase, BalancesBase, UsersBase

# Фикстура для тестирования основной функции
@pytest.fixture
def products_session():
    engine = create_engine("sqlite:///:memory:")
    ProductsBase.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


# Фикстура базы балансов в памяти
@pytest.fixture
def balances_session():
    engine = create_engine("sqlite:///:memory:")
    BalancesBase.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


# Фикстура базы сотрудников в памяти
@pytest.fixture
def users_session():
    engine = create_engine("sqlite:///:memory:")
    UsersBase.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


# Паузы и повторы запросов к Билайну в тестах не ждём
@pytest.fixture(autouse=True)
def no_beeline_sleep(monkeypatch):
    monkeypatch.setattr("services.beeline.sleep", lambda seconds: None)
