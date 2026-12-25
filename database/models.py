from sqlalchemy import String, Integer, BigInteger, Text, Boolean, Date, DateTime, Numeric
from sqlalchemy.orm import Mapped, mapped_column
from datetime import date, datetime
from decimal import Decimal

from database.engine import UsersBase, ProductsBase, BalancesBase

# Таблица пользователей
class Users(UsersBase):
    __tablename__ = "users"
    # id
    id: Mapped[int] = mapped_column(primary_key = True)
    # Ключ (чтобы при изменении .env не было дублирования данных)
    key: Mapped[str] = mapped_column(String(50), unique = True, index = True)
    # Имя
    firstname: Mapped[str] = mapped_column(String(100))
    # Фамилия
    secondname: Mapped[str] = mapped_column(String(100))
    # Отчество
    patronymic: Mapped[str] = mapped_column(String(100))
    # Короткое ФИО
    shortname: Mapped[str] = mapped_column(String(100))
    # Полное имя
    fullname: Mapped[str] = mapped_column(String(150))
    # Коротки номер Beeline
    shortnumber: Mapped[int | None] = mapped_column(Integer)
    # SID в системе (идентификатор win32, дается при установке windows)
    sid: Mapped[str | None] = mapped_column(String(200))
    # Массив ячеек для заполнения в googlesheets
    dateforsheets: Mapped[str | None] = mapped_column(String(20))
    # ID в телеграмме
    telegramid: Mapped[int | None] = mapped_column(BigInteger)
    # Идентификатор call-центра
    callcenter: Mapped[bool] = mapped_column(Boolean, default=False)

class Products(ProductsBase):
    __tablename__ = "products"
    # id
    id: Mapped[int] = mapped_column(primary_key = True)
    # id в 1С
    id_in_1c: Mapped[int] = mapped_column(Integer, index = True, unique = True)
    # Пропавшие детали из выгрузки
    lost: Mapped[bool] = mapped_column(Boolean, default=False)
    # Послежнее появление в выгрузке
    last_seen_at: Mapped[date] = mapped_column(Date)
    # Первое появление в выгрузке (у позиций, заведённых до 21.12.2026, пусто)
    first_seen_at: Mapped[date | None] = mapped_column(Date)
    # Название детали
    name: Mapped[str] = mapped_column(String(200))
    # Вкладка в каталоге
    tab: Mapped[str | None] = mapped_column(String(10))
    # Производитель
    brand: Mapped[str | None] = mapped_column(String(100))
    # Модели машин
    model: Mapped[str | None] = mapped_column(String(200))
    # Кузов
    body: Mapped[str | None] = mapped_column(String(100))
    # Года производства
    years: Mapped[str | None] = mapped_column(String(200))
    # Двигатель
    engine: Mapped[str | None] = mapped_column(String(200))
    # Состояние (новый или б/у)
    state: Mapped[str] = mapped_column(String(50))
    # Производитель
    producer: Mapped[str | None] = mapped_column(String(100))
    # Каталожный номер детали
    number: Mapped[str | None] = mapped_column(String(50))
    # Отметка о квитанции комитента
    bool_comitent: Mapped[bool] = mapped_column(Boolean, default=False)
    # Номер квитанции комитента
    comitent_number: Mapped[int | None] = mapped_column(Integer)
    # Сторона (правая или левая)
    side: Mapped[str | None] = mapped_column(String(20))
    # Часть машины (передняя или задняя)
    front_back: Mapped[str | None] = mapped_column(String(20))
    # Количество
    amount: Mapped[Decimal] = mapped_column(Numeric(12,2))
    # Цена
    price: Mapped[int] = mapped_column(Integer)
    # Наличие
    availability: Mapped[str] = mapped_column(String(50))
    # Описание
    description: Mapped[str | None] = mapped_column(Text)
    # Новинка
    new: Mapped[str | None] = mapped_column(String(100))
    # Название в интернете
    name_internet: Mapped[str | None] = mapped_column(String(200))
    # Положение (верх или низ)
    up_down: Mapped[str | None] = mapped_column(String(20))
    # Коробка передач (автомат, механика и др.)
    transmission: Mapped[str | None] = mapped_column(String(50))
    # Привод
    drive: Mapped[str | None] = mapped_column(String(50))
    # Тип кузова
    type_body: Mapped[str | None] = mapped_column(String(50))
    # Синонимы
    synonym: Mapped[str | None] = mapped_column(String(200))

# История балансов рекламных кабинетов (по ней считается средний расход)
class BalanceHistory(BalancesBase):
    __tablename__ = "balance_history"
    # id
    id: Mapped[int] = mapped_column(primary_key = True)
    # Площадка: avito, drom, yandex_direct
    platform: Mapped[str] = mapped_column(String(30), index = True)
    # Когда проверяли (время сервера)
    checked_at: Mapped[datetime] = mapped_column(DateTime, index = True)
    # Баланс в рублях
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))


# Разбор фото: одна запись на запуск, в котором что-то разобрано
class PhotoRun(ProductsBase):
    __tablename__ = "photo_runs"
    # id
    id: Mapped[int] = mapped_column(primary_key = True)
    # Когда разобрано (время сервера)
    processed_at: Mapped[datetime] = mapped_column(DateTime, index = True)
    # Сколько папок (позиций) разобрано
    folders: Mapped[int] = mapped_column(Integer)
    # Сколько фото разобрано
    photos: Mapped[int] = mapped_column(Integer)
    # Записано ли в Google Sheets (если нет — допишется при следующем разборе)
    sheets_written: Mapped[bool] = mapped_column(Boolean, default=False, index = True)

# Разбор фото: одна запись на позицию (кто загрузил и сколько фото)
class PhotoUpload(ProductsBase):
    __tablename__ = "photo_uploads"
    # id
    id: Mapped[int] = mapped_column(primary_key = True)
    # Запуск разбора
    run_id: Mapped[int] = mapped_column(Integer, index = True)
    # Когда разобрано (время сервера)
    processed_at: Mapped[datetime] = mapped_column(DateTime, index = True)
    # Номер позиции в 1С (имя папки)
    number: Mapped[str] = mapped_column(String(20))
    # Сколько фото разобрано (не больше 5)
    photos: Mapped[int] = mapped_column(Integer)
    # Владелец файлов в Windows: SID и учётка (DOMAIN\login), если определились
    owner_sid: Mapped[str | None] = mapped_column(String(200))
    owner_account: Mapped[str | None] = mapped_column(String(200))
    # Сотрудник, найденный по SID (ключ и короткое ФИО на момент разбора); нет — «Неопределено»
    user_key: Mapped[str | None] = mapped_column(String(50))
    user_name: Mapped[str | None] = mapped_column(String(100))

# Недельная сводка загрузки фото: одна запись на сотрудника за неделю (суббота–пятница)
class PhotoWeek(ProductsBase):
    __tablename__ = "photo_weeks"
    # id
    id: Mapped[int] = mapped_column(primary_key = True)
    # Начало недели (суббота)
    week_start: Mapped[date] = mapped_column(Date, index = True)
    # Сотрудник (короткое ФИО) или «Неопределено»
    person: Mapped[str] = mapped_column(String(100))
    # Сколько фото
    photos: Mapped[int] = mapped_column(Integer)

# Звонок из журнала Билайна (для статистики call-центра)
class CallRecord(ProductsBase):
    __tablename__ = "call_records"
    # id
    id: Mapped[int] = mapped_column(primary_key = True)
    # Идентификатор звонка в Билайне (по нему повторный сбор не дублирует)
    key_id: Mapped[str] = mapped_column(String(64), unique = True, index = True)
    # Начало звонка (UTC без часового пояса)
    start_time: Mapped[datetime] = mapped_column(DateTime, index = True)
    # Направление: INB или OUT
    direction: Mapped[str] = mapped_column(String(10))
    # Статус, как прислал Билайн
    status: Mapped[str] = mapped_column(String(40))
    # Номер, на который звонили (у многоканального — оканчивается на 6080)
    inbound_phone: Mapped[str] = mapped_column(String(30))
    # Номер клиента
    client_phone: Mapped[str] = mapped_column(String(30))
    # Короткий номер сотрудника-участника
    extension: Mapped[int | None] = mapped_column(Integer)
    # Длительность, мс
    duration_ms: Mapped[int] = mapped_column(Integer)
    # Внутренний звонок (в статистику не берётся)
    is_internal: Mapped[bool] = mapped_column(Boolean, default=False)

