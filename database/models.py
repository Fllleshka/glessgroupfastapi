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
