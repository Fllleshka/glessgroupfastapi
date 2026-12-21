from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

basedir = Path(__file__).resolve().parent

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=basedir / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Билайн
    beeline_api_url: str = Field(validation_alias="BEELINEAPIURL")
    beeline_header_name: str = Field(validation_alias="BEELINEAPIHEADERMETOD")
    beeline_token: SecretStr = Field(validation_alias="BEELINEAPIHEADERTOKEN")

    # Уведомления
    telegram_bot_key: SecretStr = Field(validation_alias="TELEGRAMBOTKEY")
    admin_telegram_id: int = Field(validation_alias="ADMINTELEGRAMID")
    # Прокси для Telegram, например socks5h://127.0.0.1:7890 (на сервере — mihomo); пусто — без прокси
    telegram_proxy: str | None = Field(default=None, validation_alias="TELEGRAMPROXY")

    # Google Sheets
    unknown_sheet_cell: str = Field(validation_alias="UNKNOWNSHEETCELL")

    # График
    smb_user: str = Field(validation_alias="FASTAPISMBUSER")
    smb_password: SecretStr = Field(validation_alias="FASTAPISMBPASSWORD")
    schedule_folder: str = Field(validation_alias="SCHEDULEFOLDER")
    schedule_password: SecretStr = Field(validation_alias="EXCELPASSWORDMAINFILE")

    # Данные по разборке деталей из 1С
    products_file: str = Field(validation_alias="PRODUCTSFILE")

    # Работа с прайс-листами
    pricelists_folder: str = Field(validation_alias="PRICELISTSFOLDER")
    photos_folder: str = Field(validation_alias="PHOTOFOLDER")
    photos_url: str = Field(validation_alias="PHOTOURL")
    # Папка фото 1С на 215: подпапки 1–5 и «фото товара для выгрузки на сайт»
    main1c_folder: str | None = Field(default=None, validation_alias="MAIN1CFOLDER")
    # Корень каталога Mazda EPC (на сервере D:\MazdaEPC 2020\Mazda EPC Eur 2020) — схемы для позиций без фото
    epc_folder: str | None = Field(default=None, validation_alias="EPCFOLDER")
    # Ключ таблицы Google Sheets (Logs) для учёта загрузки фото; файл ключа — databasedata/keyforgooglesheets.json
    google_sheet_key: str | None = Field(default=None, validation_alias="GOOGLESHEETKEY")

    # Авито API (ключи приложения, баланс аванса)
    avito_client_id: SecretStr | None = Field(default=None, validation_alias="AVITOAUTORIZATIONID")
    avito_client_secret: SecretStr | None = Field(default=None, validation_alias="AVITOAUTORIZATIONSECRET")

    # Яндекс Директ API (OAuth-токен логина рекламного кабинета, баланс общего счёта)
    yandex_direct_token: SecretStr | None = Field(default=None, validation_alias="YANDEXDIRECTTOKEN")
    # Адрес папки с прайс-листами в интернете, для ссылок в уведомлениях (например https://gless.group/files/)
    pricelists_url: str | None = Field(default=None, validation_alias="PRICELISTSURL")

@lru_cache
def get_settings() -> Settings:
    return Settings()