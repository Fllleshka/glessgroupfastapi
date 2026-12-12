# GlessGroup FastAPI

> Внутренний REST API автотехцентра GlessGroup (Mazda, Омск). Сервис каждую ночь загружает выгрузку товаров из 1С в базу, формирует прайс-листы для Дрома, Авито, ВКонтакте и 2ГИС, включает и выключает менеджеров call-центра по графику и присылает отчёт о каждом шаге в Telegram.

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy_2-D71F00?logo=sqlalchemy&logoColor=white)
![Pydantic](https://img.shields.io/badge/Pydantic_v2-E92063?logo=pydantic&logoColor=white)
![Pytest](https://img.shields.io/badge/Pytest-0A9EDC?logo=pytest&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/CI%2FCD-GitHub_Actions-2088FF?logo=githubactions&logoColor=white)
![IIS](https://img.shields.io/badge/Windows_Server-IIS-0078D6?logo=windows&logoColor=white)

---

## 📌 Что делает сервис

| Задача | Как решается |
|--------|--------------|
| Каталог из 1С | Выгрузка `XML` забирается с файлового сервера по SMB, проверяется Pydantic-моделью и синхронизируется с SQLite: новые позиции добавляются, изменённые обновляются, пропавшие помечаются |
| Прайс-листы | Из базы собираются фиды для **Дрома** (в наличии и под заказ), **Авито** (Avito XML v3), **ВКонтакте** и **2ГИС** (YML) с фотографиями и описаниями |
| Качество фида Авито | Номер детали (OEM) очищается по правилам Авито, бренд сверяется со справочником Авито, категория определяется по группе каталога Mazda и по названию; позиции, которые нужно поправить в 1С, выгружаются в Excel |
| Call-центр | Статусы менеджеров в виртуальной АТС Билайн включаются и выключаются по графику из защищённого паролем Excel |
| Фото товаров | Каждый час папки с фото от кладовщиков разбираются: до 5 фото на позицию приводятся к 1920×1080 и раскладываются по папкам 1–5 на двух серверах (1С и сайт); сравнение и синхронизация папок двух серверов |
| Балансы | Каждое утро — баланс Авито (API), Дрома (кабинет) и Яндекс Директа (API), средний расход за 7 дней и на сколько дней хватит денег |
| Уведомления | После каждой операции в Telegram приходит карточка с итогом, файлами и ссылками; Telegram доступен через локальный прокси |
| Мониторинг | `/health` проверяет обе базы; его же использует деплой для проверки и отката |

Все операции запускаются по расписанию Планировщика заданий Windows:

| Время (Омск) | Операция |
|---|---|
| 00:00 | Загрузка выгрузки 1С в базу |
| 00:30 | Активация менеджеров call-центра |
| 01:00 – 01:30 | Прайс-листы Дром → Авито → ВК → 2ГИС |
| 04:30 | Чистка журналов (`deploy/cleanup-logs.ps1`) |
| 11:00 – 11:10 | Балансы Авито → Дром → Яндекс Директ |
| каждый час в :00 | Разбор фото товаров (пока выключен — работает старый скрипт) |
| суббота 02:00 | Недельная сводка загрузки фото |

---

## 🏗 Архитектура

```mermaid
flowchart LR
    Sched["Планировщик Windows<br/>deploy/call-endpoint.ps1"] -->|POST /api/v1/...| API["FastAPI<br/>(IIS + HttpPlatformHandler)"]

    subgraph Routers["routers/ — HTTP-слой"]
        R1[checkstatus]
        R2[products]
        R3[pricelists]
        R4[callcenter]
        R5[balances]
        R6[photos]
    end

    subgraph Services["services/ — бизнес-логика"]
        S1["products · smb"]
        S2["drom · avito · vk · doublegis<br/>pricelists · pricelist_texts"]
        S3["schedule · beeline"]
        S4["notifications · telegram"]
        S5["balances · avito_api<br/>drom_balance · yandex_direct"]
        S6[photos]
    end

    API --> Routers
    R2 --> S1
    R3 --> S2
    R4 --> S3
    R5 --> S5
    R6 --> S6
    Routers --> S4

    S1 --> SMB[("Файл-сервер (SMB):<br/>выгрузка 1С, график Excel")]
    S1 --> DB[("SQLite<br/>products · users")]
    S2 --> DB
    S2 --> FILES[("Папка прайс-листов<br/>XML · YML · XLSX")]
    S3 --> PBX["API Билайн"]
    S5 --> ADS["Авито · Дром · Яндекс Директ"]
    S5 --> DB2[("SQLite<br/>balances")]
    S6 --> PHOTOS[("Папки фото<br/>215 (1С) · 35 (сайт)")]
    S4 --> PROXY["mihomo (SOCKS5)"] --> TG["Telegram Bot API"]
```

**Принципы:**

1. **Тонкие роутеры.** Роутер только вызывает сервис, превращает его исключения в HTTP-коды и отправляет уведомление. Вся логика — в `services/`.
2. **Конвейеры `create_*` и сборка `build_*`.** `build_*` строит XML из готовых данных и тестируется без файлов и базы; `create_*` собирает данные (настройки → фото → база), вызывает `build_*` и пишет файл.
3. **Атомарная запись.** Прайс-листы пишутся во временный файл и подменяют старый через `os.replace`, площадка никогда не видит недописанный файл.
4. **Защита базы.** Если в выгрузке 1С подозрительно мало позиций, синхронизация отменяется (409), чтобы не «потерять» каталог.
5. **Уведомление не ломает операцию.** Ошибка Telegram или прокси только пишется в лог; текст исключения в лог не попадает, потому что в адресе запроса есть токен бота.
6. **Настройки — из `.env`** через `pydantic-settings`, секреты — `SecretStr`.

---

## 📁 Структура проекта

```
glessgroupfastapi/
├── main.py                    # Приложение, подключение роутеров, /static
├── config.py                  # Настройки из .env (pydantic-settings)
├── web.config                 # IIS: HttpPlatformHandler → uvicorn
├── routers/                   # HTTP-слой
│   ├── checkstatus.py         # / и /health
│   ├── products.py            # Загрузка выгрузки 1С
│   ├── pricelists.py          # Прайс-листы
│   ├── callcenter.py          # Call-центр
│   ├── balances.py            # Балансы рекламных кабинетов
│   ├── photos.py              # Разбор и сравнение фото товаров
│   └── tests/
├── services/                  # Бизнес-логика
│   ├── products.py            # Разбор XML 1С, ProductSeed, синхронизация с базой
│   ├── smb.py                 # Чтение файлов с файл-сервера
│   ├── pricelists.py          # Общее для прайсов: фото, запись XML, выборка товаров
│   ├── pricelist_texts.py     # Тексты описаний
│   ├── drom.py · vk.py · doublegis.py · avito.py
│   ├── data/avito_brands.xml  # Справочник брендов Авито
│   ├── schedule.py            # График call-центра из Excel
│   ├── beeline.py             # API виртуальной АТС
│   ├── telegram.py            # Отправка в Telegram через прокси
│   ├── balances.py            # История балансов и прогноз
│   ├── avito_api.py · drom_balance.py · yandex_direct.py  # Источники балансов
│   ├── photos.py              # Фото: подготовка, разбор, сравнение 215 ↔ 35
│   ├── notifications.py       # Тексты уведомлений
│   └── tests/
├── schemas/modelresponse.py   # Pydantic-модели ответов
├── database/                  # SQLAlchemy 2: движки, модели, сотрудники из .env
├── deploy/
│   ├── deploy.ps1             # Деплой на IIS с проверкой /health и откатом
│   ├── call-endpoint.ps1      # Вызов ручки из Планировщика с журналом
│   ├── cleanup-logs.ps1       # Чистка журналов
│   └── scheduled-tasks.ps1    # Регистрация задач Планировщика
└── .github/workflows/deploy.yml
```

---

## 🔌 API

Базовый префикс: `/api/v1`. Документация Swagger: `/documentation`.

### Служебные
| Метод | Путь | Описание |
|---|---|---|
| GET | `/` | Сервис отвечает |
| GET | `/health` | Проверка сервиса и обеих баз; 503, если база недоступна |

### Каталог
| Метод | Путь | Описание |
|---|---|---|
| POST | `/syncproducts` | Загрузить выгрузку 1С в базу. Ответ: `created`, `updated`, `unchanged`, `lost`. Ошибки: 503 — файл недоступен, 409 — синхронизация отменена, 500 — ошибка в файле |

### Прайс-листы
| Метод | Путь | Файлы | Ответ |
|---|---|---|---|
| POST | `/createpricelistdrom` | `dromoutputinstock.xml`, `dromoutputonrequest.xml` | `in_stock`, `on_request` |
| POST | `/createpricelistavito` | `avitooutputinstock.xml`, `avitooutputinstock_tofix.xlsx` | `offers`, `to_fix` |
| POST | `/createpricelistvk` | `vkontakte.xml` | `offers` |
| POST | `/createpricelist2gis` | `2gisoutputinstock.yml` | `offers` |


**Авито:** заголовок собирается из частей названия до 100 символов; OEM приводится к латинице, цифрам и дефису (кириллица-двойники, второй номер, цвет после пробела, точки и слеши); бренд — по справочнику Авито без учёта регистра и пунктуации с ручными соответствиями; категория и подтип — по правилам названия, затем по группе каталога Mazda (`tab`). В Excel попадают позиции, которые стоит поправить в 1С, с причиной: в первую очередь новые товары без OEM, которые Авито не опубликует.

### Call-центр
| Метод | Путь | Описание |
|---|---|---|
| POST | `/inclusion/{user_id}` | Включить сотрудника по короткому номеру |
| POST | `/shutdown/{user_id}` | Выключить сотрудника |
| GET | `/receivingdatesfromexcel` | График на месяц (`year`, `month` — необязательно) |
| POST | `/activatemanagersonday` | Включить или выключить всех менеджеров на сегодня по графику |

### Балансы
| Метод | Путь | Описание |
|---|---|---|
| POST | `/balanceavito` | Аванс Авито через API |
| POST | `/balancedrom` | Баланс кабинета Дрома (сессия в `databasedata/drom_cookie.txt`) |
| POST | `/balanceyandexdirect` | Общий счёт Яндекс Директа через API |

Ответ: `platform`, `amount`, `daily_spend`, `days_left`, `status`. Баланс сохраняется в историю, средний расход считается за 7 дней; карточка уходит администратору и сотрудникам из `BALANCE_USER_KEYS`.

### Фото товаров
| Метод | Путь | Описание |
|---|---|---|
| POST | `/processphotos` | Разобрать папку «фото товара для выгрузки на сайт». Ответ: `processed`, `photos`, `skipped`, `errors` |
| POST | `/comparephotos?sync=false` | Сравнить папки 1–5 на 215 и на 35; `sync=true` — привести 35 к виду 215 |
| POST | `/weeklyphotos` | Недельная сводка: кто сколько фото загрузил за неделю (суббота–пятница) |

**Разбор:** каждая папка с номером позиции из 1С → первые 5 фото по имени файла, поворот по EXIF, вписать в 1920×1440 и обрезать по центру до высоты 1080 → `<номер>.jpg` в папки 1–5 на 215 (`MAIN1CFOLDER`) и на 35 (`PHOTOFOLDER`); исходная папка удаляется. Остальные файлы в папках 1–5 не трогаются. Откладываются до следующего разбора: имя не номер, пустые, изменённые меньше 10 минут назад, с битым фото. О битом фото — уведомление со второго разбора подряд и одно напоминание через сутки (состояние в `databasedata/photos_state.json`). Карточка приходит, только если что-то разобрано.

**Учёт загрузки:** кто загрузил — владелец первого фото в Windows, сотрудник ищется по SID (`USER_<КЛЮЧ>_SID`). Каждый разбор сначала пишется в базу (`photo_runs`, `photo_uploads`), потом в Google Sheets — таблица `GOOGLESHEETKEY`, лист «Фотографии», ключ сервисного аккаунта `databasedata/keyforgooglesheets.json`. Таблица недоступна — разбор не падает, строки дописываются при следующем разборе. Колонки ищутся по фамилиям в шапках листа. Недельная ручка считает по базе, сохраняет в `photo_weeks`, пишет строку в таблицу (повторный запуск перезаписывает неделю) и присылает карточку с ненайденными учётками.

**Сравнение:** по имени и размеру файла: нет на 35, есть только на 35, фото разные, имя не в нижнем регистре. Полный список — `comparephotos.xlsx` в папке прайс-листов. 215 главная: при `sync=true` имена приводятся к нижнему регистру на обеих машинах, недостающее и отличающееся копируется с 215, лишнее удаляется с 35. Разбор и сравнение одновременно не запускаются (409).

---

## 🔔 Уведомления в Telegram

После каждой ручки приходит карточка. Примеры:

```
✅ Прайс-лист 2ГИС обновлён
Файл: 2gisoutputinstock.yml
Позиций: 12 383
https://gless.group/files/2gisoutputinstock.yml
09.12.2026 01:30
```

```
✅ Call-центр на 10.12.2026
🟢 Иванов (201) — включён
⚪ Сидоров (202) — выключен
❔ Смирнов — нет в графике
Включено: 1 · Выключено: 1 · Нет в графике: 1
10.12.2026 00:30
```

Ошибки приходят с ❌, отмена синхронизации каталога — с ⚠️. Telegram на сервере закрыт провайдером, поэтому бот ходит через локальный SOCKS5-прокси [mihomo](https://github.com/MetaCubeX/mihomo) (`TELEGRAMPROXY`), который запускается задачей Планировщика при старте сервера.

---

## ⚙️ Конфигурация (`.env`)

Файл `.env` лежит в корне проекта и не входит в репозиторий.

| Переменная | Назначение |
|---|---|
| `PRODUCTSFILE`, `FASTAPISMBUSER`, `FASTAPISMBPASSWORD` | Выгрузка 1С на файл-сервере и доступ по SMB; под этой же учёткой подключаются папки фото (у учётки пула IIS доступа к 215 нет) |
| `SCHEDULEFOLDER`, `EXCELPASSWORDMAINFILE`, `UNKNOWNSHEETCELL` | График call-центра |
| `BEELINEAPIURL`, `BEELINEAPIHEADERMETOD`, `BEELINEAPIHEADERTOKEN` | API Билайн |
| `PRICELISTSFOLDER`, `PRICELISTSURL` | Папка прайс-листов и её адрес в интернете (для ссылок в уведомлениях) |
| `PHOTOFOLDER`, `PHOTOURL` | Папки фото сайта (35) и их адрес |
| `MAIN1CFOLDER` | Папки фото 1С (215): 1–5 и «фото товара для выгрузки на сайт» |
| `GOOGLESHEETKEY` | Таблица Google Sheets для учёта загрузки фото (ключ — `databasedata/keyforgooglesheets.json`) |
| `AVITOAUTORIZATIONID`, `AVITOAUTORIZATIONSECRET`, `YANDEXDIRECTTOKEN` | Ключи API для балансов |
| `TELEGRAMBOTKEY`, `ADMINTELEGRAMID`, `TELEGRAMPROXY` | Бот, получатель уведомлений, прокси (`socks5h://127.0.0.1:7890`) |
| `USER_<N>_…` | Сотрудники (имя, короткий номер, Telegram ID, участие в call-центре) |

---

## 🚀 Запуск

```bash
git clone https://github.com/Fllleshka/glessgroupfastapi.git
cd glessgroupfastapi
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
# положите .env в корень проекта
python main.py                   # http://127.0.0.1:8000/documentation
```

### Тесты

```bash
python -m pytest routers/tests services/tests database/tests -q
```

Сервисы тестируются на данных из фабрики (`services/tests/factories.py`) и базе SQLite в памяти; конвейеры `create_*` — через ручку с подменённым сервисом (`monkeypatch`); внешние API, файл-сервер и Telegram подменяются.

### Деплой

`push` в `master` → GitHub Actions: тесты на `ubuntu-latest` → self-hosted раннер на сервере → `deploy/deploy.ps1`: обновление кода, зависимостей, перезапуск сайта в IIS, проверка `/health`; если новая версия не отвечает — автоматический откат на предыдущую.

---

## 🗂 Старый код

В репозитории остались модули консольной версии, которые пока не перенесены в новую структуру и не подключены в `main.py`: `routers/avito.py` и `routers/drom.py` (балансы кабинетов), `routers/uptodatefiles.py` (контроль обновления файлов), `routers/updatefilein1c_7_3.py` (автоматизация 1С через PyAutoGUI), `routers/database.py` и `functions/` (старая база, генераторы прайсов, старая обработка фото). Они используют `dates.py` — модуль с настройками старой версии, который не входит в репозиторий.

---

## 🗺 Планы

- [x] Роутер балансов: Авито (API), Дром, Яндекс Директ — с уведомлением, на сколько дней хватит средств
- [x] Разбор фото товаров и сравнение папок 215 ↔ 35
- [x] Фото: кто сколько загрузил (владелец файла → сотрудник) — в Google Sheets (лист «Фотографии») и в карточку Telegram
- [x] Фото: отдельная ручка недельной сводки загрузок по сотрудникам с сохранением в базу
- [ ] Отключить старые генераторы прайсов (консольная версия)
- [ ] Перенести или удалить старый код, убрать `dates.py` и лишние зависимости
- [ ] Ночная проверка: обновилась ли выгрузка 1С, и общий отчёт за ночь
- [ ] Масла и жидкости в прайсе Авито
- [x] Ротация журналов на сервере

---

## 👤 Автор

**Владислав Флейснер** — [github.com/Fllleshka](https://github.com/Fllleshka)
