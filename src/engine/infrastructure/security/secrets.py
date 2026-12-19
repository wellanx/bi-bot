"""Docker Secrets & environment secret loader (T-08.2, NFR-006, TR-05).

Reads production secrets from /run/secrets/<name> first (or a custom secrets_dir),
falling back to environment variables only when allowed. Never logs or embeds
raw secret values in error messages.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SECRETS_DIR = Path("/run/secrets")


class MissingSecretError(RuntimeError):
    """Raised when a required secret cannot be loaded from Docker Secrets or env."""


def load_secret(
    secret_name: str,
    env_var: str | None = None,
    *,
    secrets_dir: Path = DEFAULT_SECRETS_DIR,
    required: bool = True,
) -> str | None:
    """Load a secret from Docker Secrets file first, then env_var fallback."""
    secret_file = secrets_dir / secret_name
    if secret_file.is_file():
        value = secret_file.read_text(encoding="utf-8").strip()
        if value:
            return value

    key = env_var or secret_name.upper()
    env_val = os.environ.get(key, "").strip()
    if env_val:
        return env_val

    if required:
        raise MissingSecretError(
            f"Required secret {secret_name!r} not found in {secrets_dir} or env {key!r}"
        )
    return None


@dataclass(frozen=True, slots=True)
class RuntimeSecrets:
    """Container for runtime secrets with redacted repr (TR-05)."""

    bot_token: str
    jwt_secret: str
    aead_key_b64: str
    webhook_secret: str
    telegram_hash_salt: str

    def __repr__(self) -> str:
        return (
            "RuntimeSecrets(bot_token='***', jwt_secret='***', "
            "aead_key_b64='***', webhook_secret='***', telegram_hash_salt='***')"
        )


def load_runtime_secrets(secrets_dir: Path = DEFAULT_SECRETS_DIR) -> RuntimeSecrets:
    """Load all production runtime secrets without exposing values in exceptions."""
    return RuntimeSecrets(
        bot_token=load_secret("bot_token", "TELEGRAM_BOT_TOKEN", secrets_dir=secrets_dir) or "",
        jwt_secret=load_secret("jwt_secret", "JWT_SECRET_KEY", secrets_dir=secrets_dir) or "",
        aead_key_b64=load_secret("aead_key", "APP_AEAD_KEY_B64", secrets_dir=secrets_dir) or "",
        webhook_secret=(
            load_secret("webhook_secret", "TELEGRAM_WEBHOOK_SECRET", secrets_dir=secrets_dir)
            or ""
        ),
        telegram_hash_salt=(
            load_secret(
                "telegram_hash_salt",
                "TELEGRAM_USER_HASH_SALT",
                secrets_dir=secrets_dir,
                required=False,
            )
            or "adaptive-engine-tg-salt"
        ),
    )
