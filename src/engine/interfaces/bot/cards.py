"""DEC-09 Telegram bot recommendation & outlier confirmation cards (T-08.5).

Covers FR-017 (3-part explanation + confidence), BR-010 (non-causal wording),
NFR-008 (causal_lint), DEC-09 (lowercase, zero emojis, zero internal codes).
"""

from __future__ import annotations

from dataclasses import dataclass

from engine.domain.decisions.explainability import run_causal_lint
from engine.interfaces.api.presenters import (
    format_confidence,
    format_rule_title,
)


@dataclass(frozen=True, slots=True)
class InlineButton:
    text: str
    callback_data: str


@dataclass(frozen=True, slots=True)
class BotReply:
    """Structured bot response usable by both aiogram 3 and deterministic tests."""

    text: str
    inline_keyboard: tuple[tuple[InlineButton, ...], ...] = ()
    edit_in_place: bool = False


def render_proposal_card(
    proposal_ref: str,
    rule_id: str,
    confidence: str,
    action_text: str,
    evidence_text: str,
    caveat_text: str,
    *,
    requires_confirmation: bool = True,
    blocked_by_safety: bool = False,
) -> BotReply:
    """Render a 3-part recommendation card strictly compliant with FR-017 & DEC-09."""
    title = format_rule_title(rule_id)
    conf_label = format_confidence(confidence)

    header = (
        "■ заблокировано ограничением безопасности"
        if blocked_by_safety
        else f"{title} · {conf_label}"
    )

    body = (
        f"{header}\n\n"
        f"предложение: {action_text.strip().lower()}\n"
        f"данные: {evidence_text.strip().lower()}\n"
        f"оговорка: {caveat_text.strip().lower()}"
    )

    lint_res = run_causal_lint(body)
    if not lint_res.passed:
        raise ValueError(
            f"Bot recommendation card failed causal_lint: {lint_res.violations}"
        )

    keyboard: tuple[tuple[InlineButton, ...], ...] = ()
    if requires_confirmation and not blocked_by_safety:
        keyboard = (
            (
                InlineButton(text="применить", callback_data=f"proposal:accept:{proposal_ref}"),
                InlineButton(text="отклонить", callback_data=f"proposal:reject:{proposal_ref}"),
            ),
        )

    return BotReply(text=body, inline_keyboard=keyboard)


def render_outlier_card(
    table_name: str,
    obs_id: str,
    metric_label: str,
    observed_value: str,
    typical_value: str,
    obs_date_label: str,
) -> BotReply:
    """Render a >4 MAD quarantined observation confirmation card (FR-002, DEC-09)."""
    text = (
        "▲ необычное значение — требуется проверка\n\n"
        f"введённое значение {metric_label.lower()} ({observed_value}, {obs_date_label}) "
        f"сильно отличается от привычного ряда ({typical_value}) и временно исключено из расчёта."
    )
    keyboard = (
        (
            InlineButton(
                text="подтвердить",
                callback_data=f"outlier:confirm:{table_name}:{obs_id}",
            ),
            InlineButton(
                text="исключить",
                callback_data=f"outlier:reject:{table_name}:{obs_id}",
            ),
        ),
    )
    return BotReply(text=text, inline_keyboard=keyboard)
