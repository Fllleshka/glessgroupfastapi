import logging

import requests

from config import get_settings

TELEGRAM_API_URL = "https://api.telegram.org"
TELEGRAM_TIMEOUT = 15

logger = logging.getLogger(__name__)

# Отправка уведомления в Telegram (по умолчанию — администратору, ADMINTELEGRAMID).
# Ошибки не пробрасываются: уведомление не должно ломать то, о чём оно сообщает.
# Текст исключения в лог не пишем — в нём адрес запроса с токеном бота.
def send_telegram(text: str, chat_id: int | None = None) -> bool:
    try:
        settings = get_settings()
        token = settings.telegram_bot_key.get_secret_value()
        proxies = None
        if settings.telegram_proxy:
            proxies = {"http": settings.telegram_proxy, "https": settings.telegram_proxy}
        response = requests.post(f"{TELEGRAM_API_URL}/bot{token}/sendMessage",
                                 json={"chat_id": chat_id or settings.admin_telegram_id, "text": text},
                                 proxies=proxies,
                                 timeout=TELEGRAM_TIMEOUT)
    except Exception as e:
        logger.warning(f"Не удалось отправить уведомление в Telegram: {type(e).__name__}")
        return False
    if not response.ok:
        logger.warning(f"Telegram не принял уведомление: HTTP {response.status_code}")
        return False
    return True
