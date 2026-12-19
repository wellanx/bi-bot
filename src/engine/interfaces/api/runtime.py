"""Production ASGI bootstrap wiring FastAPI, Mini App, aiogram webhook, and SQLite WAL (VPS)."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.security.aead import AEADCipher, KeyRing
from engine.infrastructure.security.secrets import load_runtime_secrets
from engine.interfaces.api.app import create_fastapi_app
from engine.interfaces.api.service import ApiConfig, ApiFacade
from engine.interfaces.bot.aiogram_app import create_aiogram_dispatcher
from engine.interfaces.bot.controller import BotController
from engine.interfaces.bot.fsm_storage import SqlFsmStorage

logger = logging.getLogger("engine.runtime")


class SystemClock:
    """Real UTC/local system clock implementing application Clock port."""

    def now_utc(self) -> datetime:
        return datetime.now(tz=UTC)

    def today_local(self, timezone: str) -> date:
        try:
            tz = ZoneInfo(timezone)
        except Exception:
            tz = UTC
        return self.now_utc().astimezone(tz).date()


def _decode_aead_key(raw: str) -> bytes:
    """Decode base64/hex/raw AEAD key and ensure 32-byte length."""
    cleaned = raw.strip()
    try:
        decoded = base64.b64decode(cleaned, validate=True)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass
    try:
        decoded = bytes.fromhex(cleaned)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass
    raw_bytes = cleaned.encode("utf-8")
    if len(raw_bytes) >= 32:
        return raw_bytes[:32]
    raise ValueError("AEAD key must decode to 32 bytes (base64 or 64-char hex)")


def _open_sqlite_wal(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    apply_ddl_to_sqlite(conn)
    seed_catalog_and_versions_dbapi(conn)
    return conn


def create_production_app() -> Any:
    """FastAPI factory for uvicorn (`--factory engine.interfaces.api.runtime:create_production_app`)."""
    secrets = load_runtime_secrets()
    db_path = Path(os.environ.get("SQLITE_DB_PATH", "/data/bi_bot.db"))
    public_base_url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    auto_set_webhook = os.environ.get("AUTO_SET_WEBHOOK", "true").lower() in {"1", "true", "yes"}

    conn = _open_sqlite_wal(db_path)
    key_bytes = _decode_aead_key(secrets.aead_key_b64)
    cipher = AEADCipher(KeyRing("v1", {"v1": key_bytes}))
    repo = SQLiteDataRepository(conn=conn, aead_cipher=cipher)
    fsm = SqlFsmStorage(conn=conn)
    clock = SystemClock()

    api_config = ApiConfig(
        bot_token=secrets.bot_token,
        jwt_secret=secrets.jwt_secret,
        webhook_secret=secrets.webhook_secret,
        telegram_hash_salt=secrets.telegram_hash_salt,
    )
    facade = ApiFacade(repo=repo, clock=clock, api_config=api_config)
    controller = BotController(repo=repo, clock=clock, fsm=fsm, api_config=api_config)

    webapp_url = public_base_url or "https://localhost:8443"
    dp = create_aiogram_dispatcher(controller=controller, webapp_url=webapp_url)

    from aiogram import Bot
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, MenuButtonWebApp, WebAppInfo

    bot = Bot(token=secrets.bot_token)

    async def _handle_webhook(update_payload: dict[str, Any]) -> None:
        await dp.feed_raw_update(bot, update_payload)

    async def _checkin_reminder_loop() -> None:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text=str(i), callback_data=f"chk:sleep:{i}")
                    for i in range(1, 6)
                ]
            ]
        )
        while True:
            try:
                now_utc = clock.now_utc()
                due = repo.list_due_checkin_reminders(now_utc)
                for item in due:
                    chat_id = int(item["telegram_chat_id"])
                    athlete_id = item["athlete_id"]
                    local_date = item["local_date"]
                    try:
                        fsm.set_state(chat_id, chat_id, "checkin:sleep")
                        fsm.set_data(chat_id, chat_id, {})
                        await bot.send_message(
                            chat_id=chat_id,
                            text="утренний чек-ин.\nоцените качество сна (1 — плохо, 5 — отлично):",
                            reply_markup=kb,
                        )
                        repo.mark_checkin_reminder_sent(athlete_id, local_date, now_utc)
                        logger.info("Sent check-in reminder to chat_id=%s", chat_id)
                    except Exception as exc:
                        logger.warning("Failed to send check-in reminder to %s: %s", chat_id, exc)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Check-in reminder loop error: %s", exc)
            await asyncio.sleep(30)

    app = create_fastapi_app(facade=facade, webhook_handler=_handle_webhook)

    @asynccontextmanager
    async def _lifespan(_app: Any) -> AsyncIterator[None]:
        if auto_set_webhook and public_base_url:
            webhook_url = f"{public_base_url}/api/v1/telegram/webhook"
            try:
                await bot.set_webhook(
                    url=webhook_url,
                    secret_token=secrets.webhook_secret,
                    drop_pending_updates=False,
                )
                logger.info("Telegram webhook registered at %s", webhook_url)
            except Exception as exc:
                logger.warning("Failed to register Telegram webhook: %s", exc)
            try:
                await bot.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(
                        text="аналитика",
                        web_app=WebAppInfo(url=webapp_url),
                    )
                )
                logger.info("Telegram menu button registered for %s", webapp_url)
            except Exception as exc:
                logger.warning("Failed to register Telegram menu button: %s", exc)
        reminder_task = asyncio.create_task(_checkin_reminder_loop())
        try:
            yield
        finally:
            reminder_task.cancel()
            try:
                await reminder_task
            except asyncio.CancelledError:
                pass
            await bot.session.close()
            conn.close()

    app.router.lifespan_context = _lifespan
    return app
