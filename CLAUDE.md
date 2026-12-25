# CLAUDE.md — GlessGroup FastAPI

Внутренний REST API компании GlessGroup (автозапчасти Mazda, Омск). Сюда постепенно переносится логика старых консольных скриптов: выгрузка 1С, прайс-листы для площадок, call-центр.

## Как мы работаем

С 21.12.2026 (до этого код писал Владислав, Claude только объяснял и ревьюил):

- **Решения — на Claude Opus 5.5, код — на Claude Sonnet 5.5.** В чате на Opus обсуждаем задачу и принимаем решения; код и тесты по точному заданию пишет помощник (sub-agent) на Sonnet. Opus проверяет результат: перечитывает код, гоняет тесты, смотрит картинки и вывод.
- **Порядок:** задание помощнику → ревью → файлы в проект на Маке → Владислав прогоняет полный набор тестов у себя (`python -m pytest routers/tests services/tests database/tests deploy/tests -q`) → Claude коммитит → Владислав пушит из PyCharm → деплой через CI.
- **Коммиты делает Claude**: из оболочки на Маке, явным списком файлов (не `git add .`), автор — Владислав (как в последнем коммите), в конце сообщения строки `Co-Authored-By` и `Claude-Session`. `.idea/` не коммитить.
- После смены зависимостей сверять установленные версии (`pip show …`): `pip install -r` может упасть на одном пакете и не поставить ничего, а тесты пройдут на старых версиях.
- Новые модули стараться делать без зависимостей от базы и FastAPI там, где это естественно (как `services/epc.py`), — их можно проверить и без полного окружения.
- Объяснения с прицелом на собеседование: почему так, как это называется, где частая ошибка.
- При ревью всегда перечитывать актуальные версии всех затронутых файлов, а не опираться на прошлый diff.
- Ответы на русском. Команды для сервера — сразу готовым PowerShell.
- **Не открывать и не печатать** `.env` и `dates.py`, в них секреты. Не задевать их и grep-ом по проекту.

## Окружение

- Разработка: Mac (Intel), PyCharm, Python 3.13, `.venv` в корне проекта.
- Продакшен: Windows Server 2022, сервер SPEED-DEMON-II, IIS, сайт `glessapi` (`E:\glessgroupfastapi`), домен https://apigless.gless.group, документация `/documentation`.
- Запуск под IIS: `web.config` (HttpPlatformHandler), порт из `HTTP_PLATFORM_PORT`.

## Деплой

`push` в `master` запускает `.github/workflows/deploy.yml`:
1. job `test` на `ubuntu-latest`: `python -m pytest routers/tests services/tests database/tests deploy/tests -q`;
2. job `deploy` на self-hosted раннере (`self-hosted, windows, glessapi`): `deploy/deploy.ps1`.

Следствия:
- В CI нет `.env` и `dates.py`. Роутеры, подключённые в `main.py`, **не должны импортировать `dates.py`**, а тесты не должны требовать настоящих настроек (подменять `get_settings`).
- Новые переменные `.env` добавлять на сервер **до** push.
- Версия приложения = `VERSION_BASE` из `version.py` + число коммитов (`<база>.<N>`): N считает `deploy.ps1` и пишет в файл `VERSION` (в `.gitignore`), без файла — `<база>.dev`. Руками меняем только `VERSION_BASE` при крупных изменениях.
- `database/tests` запускаются в CI вместе с остальными (с 11.12).

## Запуск

```bash
pip install -r requirements-dev.txt
python main.py                                  # локально, порт 8000
python -m pytest routers/tests services/tests database/tests deploy/tests -v
python -m pytest services/tests/test_doublegis.py -v
```

## Структура

| Папка / файл | Назначение |
|---|---|
| `main.py` | Приложение, подключение роутеров под префиксом `/api/v1` |
| `config.py` | `Settings` (pydantic-settings из `.env`), `get_settings()` с `lru_cache` |
| `routers/` | HTTP-слой. Подключены: `checkstatus`, `callcenter`, `products`, `pricelists`, `balances`, `photos` |
| `services/` | Новая бизнес-логика (покрыта тестами) |
| `schemas/` | Pydantic-модели ответов (`modelresponse.py`) |
| `database/` | `engine.py` (две SQLite: `users.sqlite3`, `products.sqlite3` в `databasedata/`), `models.py`, `repository.py` |
| `startup.py` | lifespan, создание папок, логирование, пути (`basedir`, `logsdir`, `staticdir`); перенесён из `functions/` 17.12 |
| `deploy/` | PowerShell-скрипты деплоя и задач Планировщика |

Старые роутеры и модули `functions/` консольной версии удалены 12.12, сама папка — 17.12 (история — в git). `dates.py` кодом не используется.

## Прайс-листы (`services/`)

- `products.py`: разбор выгрузки 1С (`ProductSeed`, `read_products`, `sync_products`) → таблица `Products`. Ручка `POST /api/v1/syncproducts`, Планировщик в 00:00 по Омску.
- `pricelists.py`: общее: `ON_REQUEST`, `SERVICE`, `build_photo_index`, `add_field`, `write_xml` (атомарно, через `.tmp` + `os.replace`), `format_amount`, `load_active_products`.
- `pricelist_texts.py`: тексты описаний.
- Площадки, каждая в своём модуле и со своей логикой отбора:
  - `drom.py`: в наличии и под заказ, два файла;
  - `vk.py`: YML, только в наличии и только с фото, лимит 15 000;
  - `doublegis.py`: YML, в наличии, позиции без фото остаются, описание как в Дроме, номер первой строкой;
  - Авито: ещё не перенесён.

### Соглашения

- `build_*`: собрать XML из готовых данных (чистая функция, тестируется без базы и файлов).
- `create_*`: конвейер: настройки → индекс фото → база → `build_*` → `write_xml`. Возвращает число позиций.
- Ручки в `routers/pricelists.py`: вызывают `create_*`, логируют итог, на `OSError` отвечают 500.
- Новые прайсы пишутся в файлы `*_new` рядом со старыми. Переключение — сменой констант имён файлов, когда будут готовы все площадки.
- `build_offer` у каждой площадки свой; общая логика выносится в `pricelists.py`, только когда она действительно одинаковая (правило трёх).

## Фото товаров (`services/photos.py`, `routers/photos.py`)

- 215 = `MAIN1CFOLDER` (папки 1–5 и «фото товара для выгрузки на сайт»), 35 = `PHOTOFOLDER` (папки сайта). 215 главная.
- `process_inbox`: папка-номер → первые 5 фото → `convert_image` (EXIF, RGB, 1920×1440, обрезка до 1080) → `<номер>.jpg` нижним регистром в 1–5 на обеих машинах, исходная папка удаляется. Заменяем только по номерам.
- Перед работой папки подключаются под `FASTAPISMBUSER` (`connect_folders` → `services/smb.py: connect_windows_share`, WNetAddConnection2 из pywin32; не на Windows — ничего не делает). Ошибки доступа (OSError) → 502 и карточка, не 500.
- Битые фото: `update_broken_state`, состояние в `databasedata/photos_state.json` (не коммитить).
- `compare_photos` / `sync_photos`: сравнение по имени и размеру; ручка `POST /comparephotos?sync=false|true`. `photos_lock` не даёт запустить разбор и синхронизацию одновременно.
- Учёт загрузки (`services/photo_stats.py`): владелец первого фото (`file_owner`, pywin32) → сотрудник по SID (`people_by_sid`, SID без приставки PySID:) → база (`PhotoRun`, `PhotoUpload` в products.sqlite3) → Google Sheets (`sync_sheets`, лист «Фотографии»: блок 1 A–D, блок 2 H2:H7 и I2, блок 4 с F30, колонки по фамилиям в шапках). Незаписанные в таблицу разборы дописываются следующим. Неделя — суббота 00:00 … пятница 24:00 (`week_bounds`), `POST /weeklyphotos` → `PhotoWeek` + строка с M2 + карточка.

## Статистика звонков (`services/call_stats.py`, `routers/callcenter.py`)

- `POST /api/v1/callstats?day=` (00:15): `beeline.fetch_calls` (`v3/statistics/recordsChart`) за D−1…D+1 по суткам, страницами по 200, с повторами при обрыве соединения, таймауте и 5xx → upsert по `key_id` в `call_records` → расчёт D и D−1 из базы (вечерние пропуски D−1 могли получить перезвон) → Google Sheets, лист «Звонки» → карточка. `notify=false` — без карточек (и ошибки), для дозаполнения прошлых дней (цикл PowerShell — в README).
- Сутки и часы работы — по Омску (`OMSK`, `WORK_HOURS`). 6080 — `inbound_phone` оканчивается на `CALLCENTER_INBOUND_SUFFIX`. Внутренние звонки хранятся, но не считаются.
- Лист транспонирован: колонка A — показатели, колонка на день (строка 1 — `ДД.ММ.ГГГГ`, строка 2 — день недели), порядок по дате; отсутствующий день вставляется (`add_day_columns`). Блоки менеджеров (8 строк, `MANAGER_LABELS`) — в порядке колонки A, новые — в конец перед «Время сбора» (`layout_managers`), строки ушедших не трогаются.
- Вставки и значения — один `spreadsheet.batch_update` (`updateCells`, строки как есть), оформление — второй (ошибка только в лог); свои правила условного форматирования (строки 7 и 8) перед добавлением удаляются.
- Старый широкий лист (`A2` = «Дата») очищается и строится заново; нераспознанное содержимое не трогается (`sheets_error`).
- Полные номера клиентов — только в базе; в карточку, таблицу и ответ идут последние 4 цифры.

## Ночная проверка (`services/freshness.py`)

- `POST /api/v1/checkpricelists` (в `routers/pricelists.py`, 02:00): `check_files` — выгрузка 1С через `smb_file_mtime`, шесть прайсов в `PRICELISTSFOLDER`; старше 24 ч, нет файла или нет доступа → `notify_freshness`. Ничего не запускает.

## Задачи Планировщика

- `deploy/scheduled-tasks.ps1` вызывается из `deploy.ps1` после `/health` (`-App`), без `exit`, ошибки — исключением; папка `\GlessAPI\` = список `$Jobs` (Path / Script / Program; At, Hourly, Weekly, AtStartup; Attempts, NoNotify, Disabled), лишние задачи удаляются, защита от списка короче 10. Работающий mihomo не пересоздаётся, если действие не изменилось. Не задачи — исход `tasks_failed`, код не откатывается.
- `deploy/call-endpoint.ps1`: повтор только если сервис не ответил (curl ≠ 0, 000, 503), до `-Attempts` (3) через 5 мин, затем карточка в Telegram (`ADMINTELEGRAMID`); ответ 4xx/5xx — без повтора.

## Уведомление о пайплайне

- Job `notify` в deploy.yml (`if: always()`, self-hosted) → `deploy/notify_pipeline.py` (python из venv сервера): результаты jobs через `needs.*`, тесты — итоговая строка pytest, деплой — `GITHUB_OUTPUT` из `deploy.ps1` (`result` = ok | rollback | rollback_failed | error). Получатели `ADMINTELEGRAMID` и `USER_FLEISNER_TELEGRAMID` из `.env` сервера, через `TELEGRAMPROXY`. Ошибка отправки пайплайн не роняет.

## Тесты

- `services/tests`: `conftest.py` (фикстура `products_session` — SQLite в памяти), `factories.py` (`make_product`).
- `routers/tests`: тесты ручек через `TestClient`, сервисы подменяются `monkeypatch`.
- Конвейеры `create_*` отдельным тестом не покрываем: проверяем `build_*` в `services/tests`, а `create_*` — через тест ручки.
- Подменять там, где используется: `monkeypatch.setattr(doublegis, "get_settings", ...)`, а не в `config`.
- Файлы и папки в тестах — через `tmp_path`.

## Не коммитить

`.env`, `dates.py`, `.idea/` (кроме общих файлов), `exportfiles/`, `routers/tests/tovar_out_new.xml`, базы `*.sqlite3`, `databasedata/drom_cookie.txt`, `databasedata/photos_state.json`.
