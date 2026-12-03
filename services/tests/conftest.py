import pytest

from sqlalchemy.orm import Session
from sqlalchemy import create_engine

from database.engine import ProductsBase

# Фикстура для тестирования основной функции
@pytest.fixture
def products_session():
    engine = create_engine("sqlite:///:memory:")
    ProductsBase.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()
