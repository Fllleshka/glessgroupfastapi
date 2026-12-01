import datetime
import os.path
import xml.etree.ElementTree
import tqdm

from fastapi import APIRouter
from functions.database import *


# Объявления роутер колл центра
database = APIRouter()
# Импорт декоратора для времени выполнения
from functions.database import executiontime

# Ручка для инициализации работы с базой данных
@database.post("/initdatabasefile",
               summary="Инициализация файла базы данных")
@executiontime
def initdatabasefile():
    pathfile = pathsfiles.pathtodatabase
    # Выполняем проверку наличие на базы данных
    if os.path.exists(pathfile):
        return {"result": "Файл не нуждается в создании"}
    else:
        # Создаём базу данных
        file = open(pathfile, "w+")
        file.close()
        print("Файл базы данных успешно создан")

        # Подключаемся к базе данных
        connection = sqlite3.connect(pathfile)
        cursor = connection.cursor()

        # Создаём таблицу spare_part
        cursor.execute('''
                           CREATE TABLE spare_part(
                               id INTEGER PRIMARY KEY AUTOINCREMENT,
                               id_in_1c INTEGER,
                               name varchar(255) NOT NULL,
                               tab INTEGER,
                               brand varchar(255),
                               model varchar(255),
                               body varchar(255),
                               years varchar(255),
                               engine varchar(255),
                               state varchar(255),
                               producer varchar(255),
                               number varchar(255),
                               side varchar(255),
                               front_back varchar(255),
                               amount varchar(255),
                               price varchar(255),
                               availability varchar(255),
                               direction text,
                               new varchar(255),
                               name_internet varchar(255),
                               up_down varchar(255),
                               transmission varchar(255),
                               drive varchar(255),
                               type_body varchar(255),
                               synonim varchar(255)) 
                            ''')
        connection.commit()
        connection.close()
        '''< Элемент
            Вкладка = "6680"
            Наименование = "Can bus decjder, CX-7"
            Марка = "MAZDA"
            Модель = ""
            Кузов = "ER,"
            Год = "2006-2012,"
            Двигатель = ""
            НовыйИли = "Б/У"
            Производитель = "Китай"
            Номер = "MZD-SS-06"
            L - R = ""
            F - R = ""
            Количество = "0"
            Цена = "0"
            Наличие = "Под заказ"
            ID = "38838"
            Описание = ""
            Новинка = ""
            НаименованиеИнтернет = ""
            ВерхНиз = ""
            КПП = ""
            WD = ""
            ВидКузова = ""
            Синоним = "" / >'''

        today = datetime.datetime.today()

        return {
            "createdate": today.strftime("%d.%m.%Y %H:%M:%S"),
            "result": "Файл успешно создан"}


# Ручка ввода актуальных данных в базу
@database.post("/insertnewdatesindatabase",
               summary="Ввод актуальных данных в базу")
@executiontime
def insertnewdatesindatabase():

    try:
        # Подключаемся к базе данных
        connection = sqlite3.connect(pathsfiles.pathtodatabase)
        cursor = connection.cursor()

        # Разбор файла
        tree = xml.etree.ElementTree.parse(pathsfiles.exportfilefrom1c)
        root = tree.getroot()
        mass = root.iter()
        next(mass)

        # Формирование данных и вставка их в базу данных
        for elem in tqdm.tqdm(mass, desc='Processing'):
            list_dates = []
            id_in_1c = elem.attrib.get('ID')
            list_dates.append(id_in_1c)
            #name = elem.attrib.get('Наименование')
            list_dates.append(elem.attrib.get('Наименование'))
            #tab = elem.attrib.get('Вкладка')
            list_dates.append(elem.attrib.get('Вкладка'))
            #brand = elem.attrib.get('Марка')
            list_dates.append(elem.attrib.get('Марка'))
            #model = elem.attrib.get('Модель')
            list_dates.append(elem.attrib.get('Модель'))
            #body = elem.attrib.get('Кузов')
            list_dates.append(elem.attrib.get('Кузов'))
            #years = elem.attrib.get('Год')
            list_dates.append(elem.attrib.get('Год'))
            #engine = elem.attrib.get('Двигатель')
            list_dates.append(elem.attrib.get('Двигатель'))
            #state = elem.attrib.get('НовыйИли')
            list_dates.append(elem.attrib.get('НовыйИли'))
            #producer = elem.attrib.get('Производитель')
            list_dates.append(elem.attrib.get('Производитель'))
            #number = elem.attrib.get('Номер')
            list_dates.append(elem.attrib.get('Номер'))
            #side = elem.attrib.get('L - R')
            list_dates.append(elem.attrib.get('L - R'))
            #front_back = elem.attrib.get('F - R')
            list_dates.append(elem.attrib.get('F - R'))
            #amount = elem.attrib.get('Количество')
            list_dates.append(elem.attrib.get('Количество'))
            #price = elem.attrib.get('Цена')
            list_dates.append(elem.attrib.get('Цена'))
            #availability = elem.attrib.get('Наличие')
            list_dates.append(elem.attrib.get('Наличие'))
            #direction = elem.attrib.get('Описание')
            list_dates.append(elem.attrib.get('Описание'))
            #new = elem.attrib.get('Новинка')
            list_dates.append(elem.attrib.get('Новинка'))
            #name_internet = elem.attrib.get('НаименованиеИнтернет')
            list_dates.append(elem.attrib.get('НаименованиеИнтернет'))
            #up_down = elem.attrib.get('ВерхНиз')
            list_dates.append(elem.attrib.get('ВерхНиз'))
            #transmission = elem.attrib.get('КПП')
            list_dates.append(elem.attrib.get('КПП'))
            #drive = elem.attrib.get('WD')
            list_dates.append(elem.attrib.get('WD'))
            #type_body = elem.attrib.get('ВидКузова')
            list_dates.append(elem.attrib.get('ВидКузова'))
            #synonim = elem.attrib.get('Синоним')
            list_dates.append(elem.attrib.get('Синоним'))
            #print(f"{id_in_1c}|{name}|{tab}|{brand}|{model}|{body}|{years}|{engine}|{state}|{producer}|{number}|{side}|{front_back}|{amount}|{price}|{availability}|{direction}|{new}|{name_internet}|{up_down}|{transmission}|{drive}|{type_body}|{synonim}")
            if searchelemindatabase(id_in_1c) == True:
                #print("Необходимо сделать UPDATE")
                updateindatabaserow(connection, cursor, list_dates)
            else:

                print("Необходимо сделать INSERT")
                print(list_dates)
                insertintodatabasenewrow(connection, cursor, list_dates)

        return {"result": "Данные обновлены"}
    except Exception as e:
        return {"result": f"Произошла ошибка: {e}"}