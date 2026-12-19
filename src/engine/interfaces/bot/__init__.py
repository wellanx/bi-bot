"""Telegram bot interface: deterministic parser, PG FSM, dialogs, and cards (T-08.3..T-08.5)."""

from engine.interfaces.bot.cards import (
    BotReply,
    InlineButton,
    render_outlier_card,
    render_proposal_card,
)
from engine.interfaces.bot.controller import BotController
from engine.interfaces.bot.fsm_storage import SqlFsmStorage
from engine.interfaces.bot.parser import (
    ParsedBodyweight,
    ParsedNutrition,
    ParsedWorkoutSet,
    parse_user_message,
)

__all__ = [
    "BotController",
    "BotReply",
    "InlineButton",
    "ParsedBodyweight",
    "ParsedNutrition",
    "ParsedWorkoutSet",
    "SqlFsmStorage",
    "parse_user_message",
    "render_outlier_card",
    "render_proposal_card",
]
