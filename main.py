from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
# Импорт локального веб сервера
import uvicorn
# Импорт библиотеки для работы с env
import os

# Импорт lifespan
from startup import lifespan, createdirs, staticdir
# Импорт роутера для проверки доступности сервиса
from routers.checkstatus import check_status
# Импорт роутера для call центра
from routers.callcenter import call_center
# Импорт роутера для синронизации данных из 1С
from routers.products import products
# Импорт роутера создания прайс-листов
from routers.pricelists import pricelists
# Импорт роутера балансов рекламных кабинетов
from routers.balances import balances
# Импорт роутера фото товаров
from routers.photos import photos
# Импорт роутера дашборда директора
from routers.dashboard import dashboard
# Импорт роутера входа на дашборд
from routers.auth import auth
# Импорт версии приложения (VERSION_BASE + число коммитов)
from version import app_version

# Сайты, которым браузер разрешает читать ответы API из JavaScript (CORS): статичный дашборд
DASHBOARD_ORIGINS = ["https://local.gless.group"]


def routers(app: FastAPI) -> None:

    # Подключаем роутеры
    app.include_router(check_status, prefix="/api/v1", tags=["CheckStatus"])
    app.include_router(call_center, prefix="/api/v1", tags=["CallCenter"])
    app.include_router(products, prefix="/api/v1", tags=["Products"])
    app.include_router(pricelists, prefix="/api/v1", tags=["Прайс листы"])
    app.include_router(balances, prefix="/api/v1", tags=["Балансы"])
    app.include_router(photos, prefix="/api/v1", tags=["Фото товаров"])
    app.include_router(dashboard, prefix="/api/v1", tags=["Дашборд"])
    app.include_router(auth, prefix="/api/v1", tags=["Вход"])

def mainapp() -> FastAPI:
    # Создаем папки:
    createdirs()
    # Объявление основного приложения
    app = FastAPI(
        title="GlessGroup FastApi",
        description="Документация для сервиса GlessGroup.",
        version=app_version(),
        docs_url="/documentation",
        lifespan=lifespan)

    # Разрешаем дашборду читать данные и входить по cookie
    app.add_middleware(CORSMiddleware, allow_origins=DASHBOARD_ORIGINS, allow_methods=["GET", "POST"],
                       allow_headers=["Content-Type"], allow_credentials=True)

    app.mount("/static", StaticFiles(directory = staticdir), name = "static")

    # Прописываем роутеры
    routers(app)

    return app
if __name__ == "__main__":
    # Прописываем порт
    port = int(os.environ.get("HTTP_PLATFORM_PORT") or os.environ.get("PORT") or 8000)
    # Прописываем перезапуск
    reload = os.environ.get("RELOAD") == "1"
    # Запускаем uvicorn сервер
    uvicorn.run("main:mainapp",
                factory = True,
                host = "127.0.0.1",
                port=port,
                reload=reload,
                proxy_headers=True,
                forwarded_allow_ips="127.0.0.1")