from sqlalchemy import create_engine, inspect, text

from database.init import ensure_columns, PRODUCTS_NEW_COLUMNS


# Таблица без новой колонки, как в старой базе
def test_ensure_columns(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.sqlite3'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT)"))
        connection.execute(text("INSERT INTO products (id, name) VALUES (1, 'Ступица')"))

    assert ensure_columns(engine, "products", PRODUCTS_NEW_COLUMNS) == ["first_seen_at"]
    assert "first_seen_at" in {column["name"] for column in inspect(engine).get_columns("products")}
    with engine.connect() as connection:
        assert connection.execute(text("SELECT name, first_seen_at FROM products")).one() == ("Ступица", None)
    # Повторный вызов ничего не добавляет
    assert ensure_columns(engine, "products", PRODUCTS_NEW_COLUMNS) == []
    engine.dispose()


def test_ensure_columns_no_table(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.sqlite3'}")

    assert ensure_columns(engine, "products", PRODUCTS_NEW_COLUMNS) == []
    engine.dispose()
