"""DEC-09 Russian UI presenters: lowercase, zero emojis, zero internal codes (T-08.1, T-08.5).

Maps internal domain enums, rule identifiers, and machine statuses into natural
Russian phrases approved in docs/DESIGN_SYSTEM.md.
"""

from __future__ import annotations

from engine.domain.models.state import (
    ChannelZone,
    ConfidenceLevel,
    DecisionRuleID,
    NutritionOperationalMode,
    TrainingOperationalMode,
)

TRAINING_MODE_LABELS: dict[str, str] = {
    TrainingOperationalMode.COLD_START.value: "накопление базовых данных",
    TrainingOperationalMode.ACTIVE_ADAPTIVE.value: "обычный режим",
    TrainingOperationalMode.DELOAD_OR_TAPER.value: "разгрузочная неделя",
    TrainingOperationalMode.SAFETY_RESTRICTED.value: "ограничение нагрузки",
    TrainingOperationalMode.ABSTENTION.value: "автоподбор приостановлен",
}

NUTRITION_MODE_LABELS: dict[str, str] = {
    NutritionOperationalMode.DISABLED.value: "питание не отслеживается",
    NutritionOperationalMode.COLD_START.value: "накопление базовых данных",
    NutritionOperationalMode.ACTIVE_ADAPTIVE.value: "обычный режим",
    NutritionOperationalMode.REDS_PAUSE_STABILIZATION.value: "пауза дефицита и стабилизация",
    NutritionOperationalMode.HARD_ABSTENTION.value: "автоподбор приостановлен",
}

CONFIDENCE_LABELS: dict[str, str] = {
    ConfidenceLevel.HIGH.value: "высокая уверенность",
    ConfidenceLevel.MODERATE.value: "средняя уверенность",
    ConfidenceLevel.LOW.value: "низкая уверенность",
}

RULE_TITLES: dict[str, str] = {
    DecisionRuleID.D1.value: "стартовый план тренировок",
    DecisionRuleID.D2.value: "проверка данных",
    DecisionRuleID.D3.value: "коррекция рабочей нагрузки",
    DecisionRuleID.D4.value: "изменение недельного объёма",
    DecisionRuleID.D5.value: "выход из плато",
    DecisionRuleID.D6.value: "разгрузочная неделя",
    DecisionRuleID.D7.value: "смена тренировочного этапа",
    DecisionRuleID.D8.value: "коррекция рациона",
    DecisionRuleID.D9.value: "ограничение безопасности",
    DecisionRuleID.D10.value: "персональная проверка фактора",
}

VERIFICATION_LABELS: dict[str, str] = {
    "matched": "● подтвердилось",
    "partial": "▲ частично",
    "diverged": "■ не подтвердилось",
    "insufficient_data": "○ мало данных",
}

RECOVERY_ZONE_LABELS: dict[str, tuple[str, str]] = {
    ChannelZone.GREEN.value: ("ok", "● норма"),
    ChannelZone.YELLOW.value: ("warn", "▲ внимание"),
    ChannelZone.RED.value: ("alert", "■ ограничение"),
    ChannelZone.INSUFFICIENT_DATA.value: ("muted", "○ мало данных"),
}

CHANNEL_LABELS: dict[str, str] = {
    "sleep_hours": "длительность сна",
    "sleep_quality": "качество сна",
    "sleep": "сон",
    "fatigue": "усталость",
    "stress": "стресс",
    "joint_pain": "суставная боль",
    "doms": "мышечная болезненность",
}

MUSCLE_LABELS: dict[str, str] = {
    "quadriceps": "квадрицепсы",
    "glutes": "ягодичные",
    "adductors": "приводящие бедра",
    "erector_spinae": "разгибатели спины",
    "upper_back": "верх спины",
    "hamstrings": "задняя поверхность бедра",
    "pectorals": "грудные",
    "upper_pectorals": "верх грудных",
    "anterior_delts": "передние дельты",
    "lateral_delts": "средние дельты",
    "posterior_delts": "задние дельты",
    "triceps": "трицепсы",
    "triceps_long_head": "длинная головка трицепса",
    "lats": "широчайшие",
    "biceps": "бицепсы",
    "rectus_femoris": "прямая мышца бедра",
    "calves": "икроножные",
    "gastrocnemius": "икры (икроножные)",
}

# Actions blocked when safety restrictions are active (D9 Priority #1)
SAFETY_BLOCKED_ACTIONS: frozenset[str] = frozenset(
    {
        "decrease_calories",
        "increase_volume",
        "increase_load",
        "cut_calories",
    }
)


def format_training_mode(mode_value: str) -> str:
    return TRAINING_MODE_LABELS.get(mode_value, "обычный режим")


def format_nutrition_mode(mode_value: str) -> str:
    return NUTRITION_MODE_LABELS.get(mode_value, "обычный режим")


def format_confidence(conf_value: str) -> str:
    return CONFIDENCE_LABELS.get(conf_value, "средняя уверенность")


def format_rule_title(rule_id_value: str) -> str:
    return RULE_TITLES.get(rule_id_value, "рекомендация")


def format_verification_status(status_value: str) -> str:
    return VERIFICATION_LABELS.get(status_value, "○ мало данных")


def format_recovery_zone(zone_value: str) -> tuple[str, str]:
    return RECOVERY_ZONE_LABELS.get(zone_value, ("muted", "○ мало данных"))


def format_channel_name(channel_name: str) -> str:
    return CHANNEL_LABELS.get(channel_name, channel_name.lower())


def format_muscle_name(muscle_name: str) -> str:
    key = muscle_name.strip().lower()
    return MUSCLE_LABELS.get(key, key.replace("_", " "))


_TEXT_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("схема dup_rir_autoregulated", "волновая прогрессия по rir"),
    ("схема double_progression", "двойная прогрессия"),
    ("dup_rir_autoregulated", "волновая прогрессия по rir"),
    ("double_progression", "двойная прогрессия"),
    ("цель powerbuilding", "цель пауэрбилдинг"),
    ("цель hypertrophy", "цель гипертрофия"),
    ("цель strength", "цель сила"),
    ("цель streetlifting", "цель стритлифтинг"),
    (" (br-001)", ""),
    (" (br-005)", ""),
    (" (br-006)", ""),
    (" (br-007)", ""),
    (" (br-008)", ""),
    (" (br-009)", ""),
    ("по правилу br-006 ", ""),
    (" br-008", ""),
    ("full body", "фулбоди"),
    ("upper/lower", "верх/низ"),
)


def sanitize_user_text(raw: str) -> str:
    """Replace any legacy internal enum/spec codes in stored Russian text."""
    text = raw.lower()
    for old, new in _TEXT_REPLACEMENTS:
        text = text.replace(old, new)
    return text


def is_safety_restricted(training_mode: str, nutrition_mode: str) -> bool:
    return training_mode in {
        TrainingOperationalMode.SAFETY_RESTRICTED.value,
        TrainingOperationalMode.ABSTENTION.value,
    } or nutrition_mode in {
        NutritionOperationalMode.REDS_PAUSE_STABILIZATION.value,
        NutritionOperationalMode.HARD_ABSTENTION.value,
    }


def is_action_blocked_by_safety(
    action_code: str,
    rule_id: str,
    training_mode: str,
    nutrition_mode: str,
) -> bool:
    """Return True if a proposal action conflicts with active safety restrictions."""
    if not is_safety_restricted(training_mode, nutrition_mode):
        return False
    if rule_id == DecisionRuleID.D9.value:
        return False
    if action_code in SAFETY_BLOCKED_ACTIONS:
        return True
    if rule_id == DecisionRuleID.D8.value and nutrition_mode in {
        NutritionOperationalMode.REDS_PAUSE_STABILIZATION.value,
        NutritionOperationalMode.HARD_ABSTENTION.value,
    }:
        return True
    return False
