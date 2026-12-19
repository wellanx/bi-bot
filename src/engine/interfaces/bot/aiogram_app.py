"""Thin aiogram 3 dispatcher and router adapter wired to BotController (T-08.3..T-08.5).

Strict DEC-09 reply keyboard (lowercase, zero emojis) with native Telegram WebApp button.
"""

from __future__ import annotations

from typing import Any

from engine.interfaces.bot.cards import BotReply
from engine.interfaces.bot.controller import BotController


def create_aiogram_dispatcher(controller: BotController, webapp_url: str) -> Any:
    """Create an aiogram 3 Dispatcher with reply keyboard and Mini App button."""
    from aiogram import Dispatcher, F, Router
    from aiogram.types import (
        CallbackQuery,
        InlineKeyboardButton,
        InlineKeyboardMarkup,
        KeyboardButton,
        Message,
        ReplyKeyboardMarkup,
        WebAppInfo,
    )

    router = Router()

    main_kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="тренировка"), KeyboardButton(text="питание и вес")],
            [
                KeyboardButton(text="чек-ин"),
                KeyboardButton(text="открыть аналитику"),
            ],
        ],
        resize_keyboard=True,
    )

    analytics_inline_kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="открыть аналитику", web_app=WebAppInfo(url=webapp_url))]
        ]
    )

    def _to_inline_markup(reply: BotReply) -> InlineKeyboardMarkup | None:
        if not reply.inline_keyboard:
            return None
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text=btn.text, callback_data=btn.callback_data)
                    for btn in row
                ]
                for row in reply.inline_keyboard
            ]
        )

    @router.message(F.text)
    async def on_text(message: Message) -> None:
        if message.from_user is None or message.text is None:
            return
        if message.text.strip().lower() == "открыть аналитику":
            await message.answer(
                "аналитика и графики готовы к открытию",
                reply_markup=analytics_inline_kb,
            )
            return
        reply = controller.handle_text(message.chat.id, message.from_user.id, message.text)
        markup = _to_inline_markup(reply)
        await message.answer(reply.text, reply_markup=markup or main_kb)

    @router.callback_query()
    async def on_callback(query: CallbackQuery) -> None:
        if query.from_user is None or query.data is None or query.message is None:
            return
        reply = controller.handle_callback(query.message.chat.id, query.from_user.id, query.data)
        markup = _to_inline_markup(reply)
        if reply.edit_in_place and hasattr(query.message, "edit_text"):
            await query.message.edit_text(reply.text, reply_markup=markup)
        else:
            await query.message.answer(reply.text, reply_markup=markup or main_kb)
        await query.answer()

    dp = Dispatcher()
    dp.include_router(router)
    return dp
