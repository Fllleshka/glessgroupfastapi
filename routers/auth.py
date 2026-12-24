import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from services.auth import (COOKIE_NAME, MAX_LOGIN_LENGTH, MAX_PASSWORD_LENGTH, SESSION_DAYS, User,
                           authenticate, create_session, delete_session, session_user)
from services.notifications import notify_login_locked

# Объявление роутера входа на дашборд
auth = APIRouter()
# Объявление логгера
logger = logging.getLogger(__name__)

LOGIN_FAILED = "Неверный логин или пароль"
# Атрибуты cookie одинаковы при установке и удалении
COOKIE_ATTRIBUTES = {"path": "/api/v1", "secure": True, "httponly": True, "samesite": "lax"}


class LoginRequest(BaseModel):
    login: str = Field(max_length=MAX_LOGIN_LENGTH)
    password: str = Field(max_length=MAX_PASSWORD_LENGTH)


class LoginResponse(BaseModel):
    login: str


# Функция-зависимость: пользователь по cookie сессии, иначе 401
def require_session(request: Request) -> User:
    token = request.cookies.get(COOKIE_NAME)
    user = session_user(token, datetime.now()) if token else None
    if user is None:
        raise HTTPException(status_code=401, detail="Нужен вход")
    return user


@auth.post("/auth/login",
           summary="Вход на дашборд",
           response_model=LoginResponse,
           description="Проверяет логин и пароль и ставит cookie сессии на 180 дней. После 5 неудач подряд "
                       "учётная запись блокируется на 15 минут, администратору уходит карточка в Telegram")
def login(body: LoginRequest, response: Response):
    now = datetime.now()
    result = authenticate(body.login, body.password, now)
    if result.user is None:
        # Ответ один для неверного пароля, неизвестного логина и блокировки.
        # Карточка уходит после ответа, чтобы запрос не ждал Telegram
        task = None
        if result.just_locked:
            logger.warning("Вход на дашборд: учётная запись заблокирована после неудачных попыток")
            task = BackgroundTask(notify_login_locked, body.login.strip().lower())
        return JSONResponse(status_code=401, content={"detail": LOGIN_FAILED}, background=task)

    token = create_session(result.user.id, now)
    response.set_cookie(COOKIE_NAME, token, max_age=SESSION_DAYS * 24 * 60 * 60, **COOKIE_ATTRIBUTES)
    return LoginResponse(login=result.user.login)


@auth.post("/auth/logout", summary="Выход с дашборда", status_code=204)
def logout(request: Request):
    token = request.cookies.get(COOKIE_NAME)
    if token:
        delete_session(token)
    response = Response(status_code=204)
    response.set_cookie(COOKIE_NAME, "", max_age=0, **COOKIE_ATTRIBUTES)
    return response


@auth.get("/auth/me", summary="Кто вошёл", response_model=LoginResponse)
def me(request: Request):
    return LoginResponse(login=require_session(request).login)
