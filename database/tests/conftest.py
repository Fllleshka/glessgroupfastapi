import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from database.engine import UsersBase


# Движок базы сотрудников в памяти: у каждого теста своя чистая база
@pytest.fixture
def users_engine():
    engine = create_engine("sqlite:///:memory:")
    UsersBase.metadata.create_all(engine)
    yield engine
    engine.dispose()


# Сессия к этой базе
@pytest.fixture
def db_session(users_engine):
    with Session(users_engine) as session:
        yield session


# Фабрика сессий к этой базе (для кода, который открывает сессию сам, как initusers)
@pytest.fixture
def users_sessionmaker(users_engine):
    return sessionmaker(bind=users_engine, autoflush=False, expire_on_commit=False)
