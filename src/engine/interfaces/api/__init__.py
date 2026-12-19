"""REST API facade and FastAPI adapter (T-08.1)."""

from engine.interfaces.api.auth import (
    AuthError,
    JwtClaims,
    TelegramWebAppIdentity,
    hash_telegram_user_id,
    issue_jwt,
    verify_jwt,
    verify_telegram_webapp_init_data,
    verify_webhook_secret,
)
from engine.interfaces.api.service import ApiError, ApiFacade

__all__ = [
    "ApiError",
    "ApiFacade",
    "AuthError",
    "JwtClaims",
    "TelegramWebAppIdentity",
    "hash_telegram_user_id",
    "issue_jwt",
    "verify_jwt",
    "verify_telegram_webapp_init_data",
    "verify_webhook_secret",
]
