from database.models import Users
from database.repository import get_manager_by_shortnumber, get_callcenter_managers


# Сотрудник с минимальным набором обязательных полей
def make_user(key: str, shortnumber: int | None, callcenter: bool) -> Users:
    return Users(key=key, firstname="Имя", secondname=key.title(), patronymic="Отчество",
                 shortname=f"{key.title()} И.О.", fullname=f"{key.title()} Имя Отчество",
                 shortnumber=shortnumber, callcenter=callcenter)


def fill(db_session) -> None:
    db_session.add_all([
        make_user("PETROV", 106, True),
        make_user("IVANOV", 105, True),
        make_user("SIDOROV", 107, False),     # не в call-центре
        make_user("KOZLOV", None, True),      # в call-центре, но без короткого номера
    ])
    db_session.commit()


# Поиск по короткому номеру
def test_get_manager_by_shortnumber(db_session):
    fill(db_session)

    assert get_manager_by_shortnumber(db_session, 105).key == "IVANOV"
    assert get_manager_by_shortnumber(db_session, 107).key == "SIDOROV"
    assert get_manager_by_shortnumber(db_session, 999) is None


# Менеджеры call-центра: только с флагом и коротким номером, по порядку ключей
def test_get_callcenter_managers(db_session):
    fill(db_session)

    assert [user.key for user in get_callcenter_managers(db_session)] == ["IVANOV", "PETROV"]


def test_get_callcenter_managers_empty(db_session):
    assert get_callcenter_managers(db_session) == []
