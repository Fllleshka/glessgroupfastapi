from database.models import Products
from decimal import Decimal

# Создание продукта для тестирования
def make_product(overrides: dict | None = None) -> Products:
    attributes = {
        "id_in_1c": 100,
        "name": "Ступица передняя",
        "state": "Новый",
        "amount": Decimal("1.00"),
        "price": 1000,
        "availability": "В наличии",
    }

    return Products(**{**attributes, **(overrides or {})})