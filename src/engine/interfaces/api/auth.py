"""Telegram WebApp initData verification and HS256 JWT tokens (T-08.1, NFR-006, AQ-004).

Implements the official Telegram Mini App HMAC-SHA256 verification algorithm
and minimal RFC 7519 HS256 JWT issue/verify using Python stdlib only.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import parse_qsl
from uuid import UUID


class AuthError(ValueError):
    """Raised when Telegram initData or JWT verification fails."""


@dataclass(frozen=True, slots=True)
class TelegramWebAppIdentity:
    """Verified Telegram user identity extracted from signed WebApp initData."""

    telegram_user_id: int
    auth_date: datetime
    language_code: str | None = None


@dataclass(frozen=True, slots=True)
class JwtClaims:
    """Verified JWT payload scoped strictly to a single athlete_id (NFR-006)."""

    athlete_id: UUID
    issued_at: int
    expires_at: int
    token_type: str = "webapp"


def hash_telegram_user_id(telegram_user_id: int, salt: str) -> str:
    """Compute a non-reversible salted SHA-256 hash of telegram_user_id (PII minimization)."""
    raw = f"{salt}:{telegram_user_id}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def verify_telegram_webapp_init_data(
    init_data: str,
    bot_token: str,
    *,
    now_utc: datetime | None = None,
    max_age_seconds: int = 86_400,
) -> TelegramWebAppIdentity:
    """Verify Telegram WebApp initData HMAC-SHA256 signature and freshness (NFR-006)."""
    if not init_data or not bot_token:
        raise AuthError("initData and bot_token must be non-empty")

    pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=False)
    data_map = dict(pairs)
    received_hash = data_map.pop("hash", None)
    if not received_hash:
        raise AuthError("Missing hash in Telegram initData")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(data_map.items()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    expected_hash = hmac.new(
        secret_key, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(expected_hash, received_hash):
        raise AuthError("Invalid Telegram initData signature")

    auth_date_raw = data_map.get("auth_date")
    if not auth_date_raw or not auth_date_raw.isdigit():
        raise AuthError("Missing or invalid auth_date in initData")
    auth_ts = int(auth_date_raw)
    now_ts = int((now_utc or datetime.now(tz=UTC)).timestamp())
    if now_ts - auth_ts > max_age_seconds or auth_ts - now_ts > 300:
        raise AuthError("Expired or future-dated Telegram initData")

    user_raw = data_map.get("user")
    if not user_raw:
        raise AuthError("Missing user object in Telegram initData")
    try:
        user_obj = json.loads(user_raw)
    except json.JSONDecodeError as exc:
        raise AuthError("Malformed user JSON in Telegram initData") from exc

    user_id = user_obj.get("id")
    if not isinstance(user_id, int) or user_id <= 0:
        raise AuthError("Invalid Telegram user id in initData")

    return TelegramWebAppIdentity(
        telegram_user_id=user_id,
        auth_date=datetime.fromtimestamp(auth_ts, tz=UTC),
        language_code=str(user_obj["language_code"]) if user_obj.get("language_code") else None,
    )


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + padding).encode("ascii"))


def issue_jwt(
    athlete_id: UUID,
    jwt_secret: str,
    *,
    now_utc: datetime | None = None,
    ttl_seconds: int = 3600,
) -> str:
    """Issue a signed HS256 JWT bound to athlete_id."""
    if not jwt_secret:
        raise AuthError("jwt_secret must be non-empty")
    now_ts = int((now_utc or datetime.now(tz=UTC)).timestamp())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(athlete_id),
        "iat": now_ts,
        "exp": now_ts + ttl_seconds,
        "typ": "webapp",
    }
    h_seg = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_seg = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_seg}.{p_seg}".encode("ascii")
    sig = hmac.new(jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_seg}.{p_seg}.{_b64url_encode(sig)}"


def verify_jwt(
    token: str,
    jwt_secret: str,
    *,
    now_utc: datetime | None = None,
) -> JwtClaims:
    """Verify HS256 JWT signature and expiration, returning athlete_id claims."""
    parts = token.split(".")
    if len(parts) != 3:
        raise AuthError("Malformed JWT")
    h_seg, p_seg, s_seg = parts
    signing_input = f"{h_seg}.{p_seg}".encode("ascii")
    expected_sig = _b64url_encode(
        hmac.new(jwt_secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected_sig, s_seg):
        raise AuthError("Invalid JWT signature")

    try:
        header = json.loads(_b64url_decode(h_seg).decode("utf-8"))
        payload = json.loads(_b64url_decode(p_seg).decode("utf-8"))
    except Exception as exc:
        raise AuthError("Invalid JWT encoding") from exc

    if header.get("alg") != "HS256":
        raise AuthError("Unsupported JWT algorithm")

    now_ts = int((now_utc or datetime.now(tz=UTC)).timestamp())
    exp = int(payload.get("exp", 0))
    iat = int(payload.get("iat", 0))
    if now_ts >= exp:
        raise AuthError("Expired JWT")

    try:
        athlete_id = UUID(str(payload["sub"]))
    except Exception as exc:
        raise AuthError("Invalid athlete_id subject in JWT") from exc

    return JwtClaims(
        athlete_id=athlete_id,
        issued_at=iat,
        expires_at=exp,
        token_type=str(payload.get("typ", "webapp")),
    )


def verify_webhook_secret(received_token: str | None, expected_secret: str) -> bool:
    """Constant-time check for X-Telegram-Bot-Api-Secret-Token."""
    if not received_token or not expected_secret:
        return False
    return hmac.compare_digest(received_token, expected_secret)
