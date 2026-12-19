"""Telegram bot conversation controller: onboarding, check-in, REDs, and logging (T-08.3..T-08.5).

Covers FR-001 (onboarding), FR-002 (workout/nutrition logging + repeat session),
FR-004 (quick 1-tap check-in edited in-place with sleep, fatigue, stress 1-5 & pain 0-10),
FR-015 / AQ-005 (REDs CAT2 screening), FR-017 (3-part confirmation callbacks),
DEC-09 (strict lowercase, zero emojis, zero internal codes).
"""

from __future__ import annotations

from uuid import UUID, uuid4

from engine.application.ports import Clock, DataRepositoryPort
from engine.domain.catalog import ExerciseCatalog, load_canonical_catalog
from engine.interfaces.api.auth import hash_telegram_user_id
from engine.interfaces.api.service import ApiConfig, ApiError, ApiFacade
from engine.interfaces.bot.cards import BotReply, InlineButton, render_proposal_card
from engine.interfaces.bot.fsm_storage import SqlFsmStorage
from engine.interfaces.bot.parser import (
    ParsedBodyweight,
    ParsedNutrition,
    ParsedWorkoutSet,
    parse_user_message,
)

# REDs CAT2 screening questions (AQ-005, lowercase, neutral clinical wording)
REDS_QUESTIONS: tuple[tuple[str, str], ...] = (
    (
        "recurrent_stress_fractures",
        "были ли стрессовые переломы или повторяющиеся костные травмы за последние 12 месяцев?",
    ),
    (
        "endocrine_menstrual_changes",
        "наблюдались ли длительные нарушения цикла (у женщин) или выраженное снижение либидо / утренней эрекции (у мужчин)?",
    ),
    (
        "chronic_fatigue_or_illness",
        "отмечаете ли постоянную усталость, частые простуды или необъяснимое падение работоспособности более 2 недель?",
    ),
    (
        "disordered_eating_or_fear",
        "испытываете ли навязчивый страх набора веса или эпизоды жёсткого ограничения питания?",
    ),
)


class BotController:
    """Framework-independent Telegram bot dialog controller backed by SqlFsmStorage & ApiFacade."""

    def __init__(
        self,
        repo: DataRepositoryPort,
        clock: Clock,
        fsm: SqlFsmStorage,
        api_config: ApiConfig,
        catalog: ExerciseCatalog | None = None,
    ) -> None:
        self._repo = repo
        self._clock = clock
        self._fsm = fsm
        self._cfg = api_config
        self._catalog = catalog or load_canonical_catalog()
        self._api = ApiFacade(repo=repo, clock=clock, api_config=api_config, catalog=self._catalog)

    def _resolve_or_create_athlete(self, telegram_user_id: int, chat_id: int | None = None) -> UUID:
        tg_hash = hash_telegram_user_id(telegram_user_id, self._cfg.telegram_hash_salt)
        existing = self._repo.get_athlete_id_by_telegram_hash(tg_hash)
        if existing is not None:
            athlete_id = existing
        else:
            athlete_id = uuid4()
            self._repo.create_athlete(
                athlete_id=athlete_id,
                timezone="Europe/Moscow",
                created_at=self._clock.now_utc(),
                telegram_user_hash=tg_hash,
            )
        if hasattr(self._repo, "upsert_checkin_reminder"):
            self._repo.upsert_checkin_reminder(
                athlete_id,
                telegram_chat_id=chat_id if chat_id is not None else telegram_user_id,
                updated_at=self._clock.now_utc(),
            )
        return athlete_id

    # ------------------------------------------------------------------
    # Text message entry point
    # ------------------------------------------------------------------

    def handle_text(self, chat_id: int, telegram_user_id: int, text: str) -> BotReply:
        cleaned = text.strip()
        lower = cleaned.lower()

        if lower in {"/cancel", "отмена"}:
            self._fsm.clear(chat_id, telegram_user_id)
            return BotReply(text="диалог отменён.")

        if lower == "/start":
            return self._start_onboarding(chat_id, telegram_user_id)

        if lower in {"/checkin", "чек-ин"}:
            return self._start_checkin(chat_id, telegram_user_id)

        if lower.startswith("/reminder") or lower.startswith("напоминание"):
            return self._handle_reminder_command(chat_id, telegram_user_id, cleaned)

        if lower in {"/reds", "скрининг reds"}:
            return self._start_reds_screening(chat_id, telegram_user_id)

        if lower in {"/help", "/feedback", "/contact", "помощь", "обратная связь", "поддержка"}:
            return BotReply(
                text=(
                    "все команды бота:\n"
                    "/start — настройка профиля\n"
                    "/checkin — утренний чек-ин (сон, усталость, стресс, боль)\n"
                    "/reminder 08:30 — ежедневное напоминание о чек-ине\n"
                    "/reminder off — выключить напоминание\n"
                    "/reds — скрининг энергетического дефицита (REDs)\n"
                    "/cancel — отменить текущий диалог\n"
                    "/help — список всех команд\n\n"
                    "быстрый ввод в чат:\n"
                    "• вес: 81.4\n"
                    "• питание (базовый): 2250 170 (ккал белок)\n"
                    "• питание (полный): 2250 170 65 230 (ккал белок жиры углеводы)\n\n"
                    "программа тренировок, запись подходов, графики и настройки — "
                    "в приложении (кнопка меню «аналитика» слева от поля ввода).\n\n"
                    "есть предложения или нашли ошибку? пишите: @paqoeeee"
                )
            )

        if lower in {"повторить прошлую тренировку", "/repeat", "тренировка"}:
            return BotReply(
                text=(
                    "запись подходов и программа тренировок доступны только в приложении "
                    "(кнопка меню «аналитика» слева от поля ввода)."
                )
            )

        if lower == "питание и вес":
            return BotReply(
                text=(
                    "введите утренний вес («81.4») или рацион за день:\n"
                    "базовый: «2250 170» (ккал белок)\n"
                    "полный: «2250 170 65 230» (ккал белок жиры углеводы)"
                )
            )

        # Check active FSM dialog state
        state = self._fsm.get_state(chat_id, telegram_user_id)
        if state and state.startswith("onboarding:"):
            return self._handle_onboarding_text(chat_id, telegram_user_id, state, cleaned)

        # Deterministic free-text parser (TR-03, AQ-002 — zero LLM)
        parsed = parse_user_message(cleaned, catalog=self._catalog)
        if parsed is None:
            return BotReply(
                text=(
                    "не удалось распознать запись. в чат можно отправлять:\n"
                    "вес: 81.4\n"
                    "питание: 2250 170 или 2250 170 65 230\n"
                    "тренировки и подходы записываются в приложении («аналитика»)."
                )
            )

        athlete_id = self._resolve_or_create_athlete(telegram_user_id)
        if isinstance(parsed, ParsedBodyweight):
            res = self._api.log_nutrition_and_weight(athlete_id, {"weight_kg": parsed.weight_kg})
            return BotReply(text=f"записан утренний вес: {res['weight_kg']} кг.")

        if isinstance(parsed, ParsedNutrition):
            res = self._api.log_nutrition_and_weight(
                athlete_id,
                {
                    "calories_kcal": parsed.calories_kcal,
                    "protein_g": parsed.protein_g,
                    "fat_g": parsed.fat_g,
                    "carbs_g": parsed.carbs_g,
                },
            )
            if parsed.fat_g is not None and parsed.carbs_g is not None:
                return BotReply(
                    text=(
                        f"записан рацион: {res['calories_kcal']} ккал · "
                        f"белок {res['protein_g']} г · жиры {res['fat_g']} г · углеводы {res['carbs_g']} г."
                    )
                )
            return BotReply(
                text=f"записан рацион: {res['calories_kcal']} ккал · белок {res['protein_g']} г."
            )

        if isinstance(parsed, ParsedWorkoutSet):
            return BotReply(
                text=(
                    "запись подходов перенесена в приложение — откройте кнопку меню «аналитика» "
                    "слева от поля ввода."
                )
            )

        return BotReply(text="запись не обработана.")

    # ------------------------------------------------------------------
    # Callback query entry point
    # ------------------------------------------------------------------

    def handle_callback(self, chat_id: int, telegram_user_id: int, data: str) -> BotReply:
        parts = data.split(":")
        prefix = parts[0] if parts else ""

        if prefix == "workout" and len(parts) == 2 and parts[1] == "repeat":
            return self._handle_repeat_last(telegram_user_id)

        if prefix == "onb":
            return self._handle_onboarding_callback(chat_id, telegram_user_id, parts)

        if prefix == "chk":
            return self._handle_checkin_callback(chat_id, telegram_user_id, parts)

        if prefix == "reds":
            return self._handle_reds_callback(chat_id, telegram_user_id, parts)

        if prefix == "proposal" and len(parts) == 3:
            action, prop_id_str = parts[1], parts[2]
            athlete_id = self._resolve_or_create_athlete(telegram_user_id)
            try:
                res = self._api.decide_proposal(athlete_id, UUID(prop_id_str), accept=(action == "accept"))
                return BotReply(text=f"● рекомендация: {res['status']}.", edit_in_place=True)
            except ApiError as exc:
                return BotReply(text=f"■ {exc.detail}.", edit_in_place=True)

        if prefix == "outlier" and len(parts) == 4:
            action, table_name, obs_id_str = parts[1], parts[2], parts[3]
            athlete_id = self._resolve_or_create_athlete(telegram_user_id)
            try:
                res = self._api.resolve_outlier(
                    athlete_id, table_name, UUID(obs_id_str), confirm_as_real=(action == "confirm")
                )
                return BotReply(text=f"● {res['status']}.", edit_in_place=True)
            except ApiError as exc:
                return BotReply(text=f"■ {exc.detail}.", edit_in_place=True)

        return BotReply(text="неизвестное действие.")

    # ------------------------------------------------------------------
    # Onboarding FSM (FR-001)
    # ------------------------------------------------------------------

    def _start_onboarding(self, chat_id: int, telegram_user_id: int) -> BotReply:
        self._resolve_or_create_athlete(telegram_user_id)
        self._fsm.set_state(chat_id, telegram_user_id, "onboarding:age")
        self._fsm.set_data(chat_id, telegram_user_id, {})
        return BotReply(text="настройка профиля. укажите возраст (полных лет):")

    def _handle_onboarding_text(
        self, chat_id: int, telegram_user_id: int, state: str, text: str
    ) -> BotReply:
        step = state.split(":", 1)[1]
        if step == "age":
            if not text.isdigit() or not (14 <= int(text) <= 95):
                return BotReply(text="введите возраст числом от 14 до 95:")
            self._fsm.update_data(chat_id, telegram_user_id, age_years=int(text))
            self._fsm.set_state(chat_id, telegram_user_id, "onboarding:sex")
            return BotReply(
                text="укажите биологический пол (нужен для расчёта RMR и порогов питания):",
                inline_keyboard=(
                    (
                        InlineButton(text="мужской", callback_data="onb:sex:male"),
                        InlineButton(text="женский", callback_data="onb:sex:female"),
                    ),
                ),
            )

        if step == "height":
            try:
                h = float(text.replace(",", "."))
                assert 120.0 <= h <= 230.0
            except Exception:
                return BotReply(text="введите рост в см (например, 180):")
            self._fsm.update_data(chat_id, telegram_user_id, height_cm=h)
            self._fsm.set_state(chat_id, telegram_user_id, "onboarding:weight")
            return BotReply(text="укажите текущий вес в кг (например, 81.4):")

        if step == "weight":
            try:
                w = float(text.replace(",", "."))
                assert 35.0 <= w <= 250.0
            except Exception:
                return BotReply(text="введите вес в кг (например, 81.4):")
            self._fsm.update_data(chat_id, telegram_user_id, weight_kg=w)
            self._fsm.set_state(chat_id, telegram_user_id, "onboarding:exp")
            return BotReply(text="укажите стаж силовых тренировок в месяцах (например, 18):")

        if step == "exp":
            if not text.isdigit() or not (0 <= int(text) <= 600):
                return BotReply(text="введите стаж в месяцах числом (0–600):")
            self._fsm.update_data(chat_id, telegram_user_id, training_experience_months=int(text))
            self._fsm.set_state(chat_id, telegram_user_id, "onboarding:goal")
            return BotReply(
                text="выберите основную цель тренировок:",
                inline_keyboard=(
                    (
                        InlineButton(text="гипертрофия", callback_data="onb:tgoal:hypertrophy"),
                        InlineButton(text="сила", callback_data="onb:tgoal:strength"),
                    ),
                    (
                        InlineButton(text="пауэрбилдинг", callback_data="onb:tgoal:powerbuilding"),
                        InlineButton(text="стритлифтинг", callback_data="onb:tgoal:streetlifting"),
                    ),
                ),
            )

        return BotReply(text="выберите вариант кнопкой выше или введите /cancel для отмены.")

    def _handle_onboarding_callback(
        self, chat_id: int, telegram_user_id: int, parts: list[str]
    ) -> BotReply:
        if len(parts) < 3:
            return BotReply(text="некорректный выбор.")
        field, val = parts[1], parts[2]

        if field == "sex":
            self._fsm.update_data(chat_id, telegram_user_id, sex=val)
            self._fsm.set_state(chat_id, telegram_user_id, "onboarding:height")
            return BotReply(text="укажите рост в см (например, 180):", edit_in_place=True)

        if field == "tgoal":
            self._fsm.update_data(chat_id, telegram_user_id, training_goal=val)
            self._fsm.set_state(chat_id, telegram_user_id, "onboarding:ngoal")
            return BotReply(
                text="выберите цель по питанию:",
                inline_keyboard=(
                    (
                        InlineButton(text="снижение жира", callback_data="onb:ngoal:fat_loss"),
                        InlineButton(text="поддержание", callback_data="onb:ngoal:maintenance_recomp"),
                    ),
                    (
                        InlineButton(text="набор массы", callback_data="onb:ngoal:muscle_gain"),
                    ),
                ),
                edit_in_place=True,
            )

        if field == "ngoal":
            self._fsm.update_data(chat_id, telegram_user_id, nutrition_goal=val)
            self._fsm.set_state(chat_id, telegram_user_id, "onboarding:nmode")
            return BotReply(
                text="выберите режим учёта питания:",
                inline_keyboard=(
                    (
                        InlineButton(text="полный (ккал + бжу)", callback_data="onb:nmode:full"),
                        InlineButton(text="базовый (ккал + белок)", callback_data="onb:nmode:basic"),
                    ),
                ),
                edit_in_place=True,
            )

        if field == "nmode":
            self._fsm.update_data(chat_id, telegram_user_id, nutrition_mode=val)
            self._fsm.set_state(chat_id, telegram_user_id, "onboarding:freq")
            return BotReply(
                text="сколько тренировок в неделю планируете?",
                inline_keyboard=(
                    tuple(
                        InlineButton(text=str(n), callback_data=f"onb:freq:{n}")
                        for n in (2, 3, 4, 5)
                    ),
                ),
                edit_in_place=True,
            )

        if field == "freq":
            freq_val = max(2, min(5, int(val)))
            data = self._fsm.update_data(
                chat_id,
                telegram_user_id,
                weekly_frequency=freq_val,
                timezone="Europe/Moscow",
            )
            if data.get("training_goal") == "hybrid":
                data["training_goal"] = "powerbuilding"
            athlete_id = self._resolve_or_create_athlete(telegram_user_id)
            try:
                self._api.upsert_profile(athlete_id, data)
            except ApiError as exc:
                return BotReply(text=f"■ {exc.detail}. начните настройку заново через /start.")
            self._fsm.clear(chat_id, telegram_user_id)
            return BotReply(
                text=(
                    "● профиль сохранён.\n"
                    "в чат можно отправлять вес («81.4»), питание («2250 170 65 230») "
                    "и проходить утренний чек-ин (/checkin).\n"
                    "программа тренировок и запись подходов — в приложении (кнопка меню «аналитика»).\n"
                    "предложения и обратная связь: @paqoeeee"
                ),
                edit_in_place=False,
            )

        return BotReply(text="некорректный шаг настройки.")

    # ------------------------------------------------------------------
    # 1-tap check-in edited in-place (FR-004: sleep, fatigue, stress 1-5, pain 0-10)
    # ------------------------------------------------------------------

    def _start_checkin(self, chat_id: int, telegram_user_id: int) -> BotReply:
        self._resolve_or_create_athlete(telegram_user_id)
        self._fsm.set_state(chat_id, telegram_user_id, "checkin:sleep")
        self._fsm.set_data(chat_id, telegram_user_id, {})
        return BotReply(
            text="утренний чек-ин.\nоцените качество сна (1 — плохо, 5 — отлично):",
            inline_keyboard=(
                tuple(InlineButton(text=str(i), callback_data=f"chk:sleep:{i}") for i in range(1, 6)),
            ),
        )

    def _handle_checkin_callback(
        self, chat_id: int, telegram_user_id: int, parts: list[str]
    ) -> BotReply:
        if len(parts) != 3:
            return BotReply(text="некорректный ответ чек-ина.")
        metric, raw_val = parts[1], parts[2]
        val = int(raw_val)

        if metric == "sleep":
            self._fsm.update_data(chat_id, telegram_user_id, sleep_quality=val)
            self._fsm.set_state(chat_id, telegram_user_id, "checkin:fatigue")
            return BotReply(
                text="оцените усталость (1 — разбитость, 5 — бодро):",
                inline_keyboard=(
                    tuple(InlineButton(text=str(i), callback_data=f"chk:fatigue:{i}") for i in range(1, 6)),
                ),
                edit_in_place=True,
            )

        if metric == "fatigue":
            self._fsm.update_data(chat_id, telegram_user_id, fatigue=val)
            self._fsm.set_state(chat_id, telegram_user_id, "checkin:stress")
            return BotReply(
                text="оцените уровень стресса (1 — высокий, 5 — спокойно):",
                inline_keyboard=(
                    tuple(InlineButton(text=str(i), callback_data=f"chk:stress:{i}") for i in range(1, 6)),
                ),
                edit_in_place=True,
            )

        if metric == "stress":
            self._fsm.update_data(chat_id, telegram_user_id, stress=val)
            self._fsm.set_state(chat_id, telegram_user_id, "checkin:pain")
            row1 = tuple(InlineButton(text=str(i), callback_data=f"chk:pain:{i}") for i in range(0, 6))
            row2 = tuple(InlineButton(text=str(i), callback_data=f"chk:pain:{i}") for i in range(6, 11))
            return BotReply(
                text="суставная боль (0 — нет, 10 — сильная; 5–10 — зона ограничения):",
                inline_keyboard=(row1, row2),
                edit_in_place=True,
            )

        if metric == "pain":
            data = self._fsm.update_data(chat_id, telegram_user_id, joint_pain=val)
            athlete_id = self._resolve_or_create_athlete(telegram_user_id)
            self._api.log_recovery_checkin(athlete_id, data)
            self._fsm.clear(chat_id, telegram_user_id)
            warn = (
                "\n■ зафиксирована выраженная суставная боль (≥ 5/10): включён режим ограничения нагрузки."
                if val >= 5
                else ""
            )
            return BotReply(
                text=(
                    f"● чек-ин сохранён: сон {data['sleep_quality']}/5 · "
                    f"усталость {data['fatigue']}/5 · стресс {data['stress']}/5 · "
                    f"боль {data['joint_pain']}/10.{warn}"
                ),
                edit_in_place=True,
            )

        return BotReply(text="некорректный шаг чек-ина.")

    def _handle_reminder_command(
        self, chat_id: int, telegram_user_id: int, raw_text: str
    ) -> BotReply:
        athlete_id = self._resolve_or_create_athlete(telegram_user_id, chat_id=chat_id)
        tokens = raw_text.split()
        if len(tokens) >= 2:
            arg = tokens[1].strip().lower()
            if arg in {"off", "выкл", "стоп"}:
                self._api.update_checkin_reminder(athlete_id, {"enabled": False, "reminder_time": "08:30"})
                return BotReply(text="● напоминание о чек-ине выключено.")
            try:
                res = self._api.update_checkin_reminder(
                    athlete_id, {"enabled": True, "reminder_time": arg}
                )
                return BotReply(
                    text=f"● напоминание о чек-ине включено на {res['reminder_time']} ({res['timezone']})."
                )
            except ApiError as exc:
                return BotReply(text=f"■ {exc.detail}.")
        rem = (
            self._repo.get_checkin_reminder(athlete_id)
            if hasattr(self._repo, "get_checkin_reminder")
            else {"enabled": False, "reminder_time": "08:30"}
        )
        status = f"включено на {rem['reminder_time']}" if rem["enabled"] else "выключено"
        return BotReply(
            text=(
                f"напоминание о чек-ине сейчас: {status}.\n"
                "настроить время можно в приложении (вкладка «восстановление») "
                "или командой: /reminder 08:30 (выключить: /reminder off)."
            )
        )

    # ------------------------------------------------------------------
    # REDs CAT2 Screening FSM (FR-015, AQ-005 — encrypted via AEAD)
    # ------------------------------------------------------------------

    def _start_reds_screening(self, chat_id: int, telegram_user_id: int) -> BotReply:
        self._resolve_or_create_athlete(telegram_user_id)
        self._fsm.set_state(chat_id, telegram_user_id, "reds:0")
        self._fsm.set_data(chat_id, telegram_user_id, {"answers": {}})
        _, q_text = REDS_QUESTIONS[0]
        return BotReply(
            text=f"скрининг REDs (вопрос 1 из {len(REDS_QUESTIONS)}):\n{q_text}",
            inline_keyboard=(
                (
                    InlineButton(text="да", callback_data="reds:0:1"),
                    InlineButton(text="нет", callback_data="reds:0:0"),
                ),
            ),
        )

    def _handle_reds_callback(
        self, chat_id: int, telegram_user_id: int, parts: list[str]
    ) -> BotReply:
        if len(parts) != 3:
            return BotReply(text="некорректный ответ скрининга.")
        idx = int(parts[1])
        ans = parts[2] == "1"
        if not (0 <= idx < len(REDS_QUESTIONS)):
            return BotReply(text="некорректный индекс вопроса.")

        state_data = self._fsm.get_data(chat_id, telegram_user_id)
        answers = dict(state_data.get("answers", {}))
        key, _ = REDS_QUESTIONS[idx]
        answers[key] = ans
        self._fsm.update_data(chat_id, telegram_user_id, answers=answers)

        next_idx = idx + 1
        if next_idx < len(REDS_QUESTIONS):
            self._fsm.set_state(chat_id, telegram_user_id, f"reds:{next_idx}")
            _, next_q = REDS_QUESTIONS[next_idx]
            return BotReply(
                text=f"скрининг REDs (вопрос {next_idx + 1} из {len(REDS_QUESTIONS)}):\n{next_q}",
                inline_keyboard=(
                    (
                        InlineButton(text="да", callback_data=f"reds:{next_idx}:1"),
                        InlineButton(text="нет", callback_data=f"reds:{next_idx}:0"),
                    ),
                ),
                edit_in_place=True,
            )

        athlete_id = self._resolve_or_create_athlete(telegram_user_id)
        res = self._api.log_reds_screening(athlete_id, {"answers": answers})
        self._fsm.clear(chat_id, telegram_user_id)
        flags = int(res["positive_flags_count"])
        if flags >= 2:
            return BotReply(
                text=(
                    f"■ скрининг REDs завершён (положительных признаков: {flags}).\n"
                    "активирована пауза дефицита и стабилизация; рекомендуется очная консультация спортивного врача."
                ),
                edit_in_place=True,
            )
        return BotReply(
            text=f"● скрининг REDs завершён (положительных признаков: {flags}). данные сохранены в зашифрованном виде.",
            edit_in_place=True,
        )

    # ------------------------------------------------------------------
    # Repeat last workout & helper
    # ------------------------------------------------------------------

    def _handle_repeat_last(self, telegram_user_id: int) -> BotReply:
        athlete_id = self._resolve_or_create_athlete(telegram_user_id)
        try:
            res = self._api.repeat_last_workout(athlete_id)
        except ApiError as exc:
            return BotReply(text=f"○ {exc.detail}.")
        return BotReply(
            text=f"● повторена тренировка от {res['source_date']}: скопировано подходов — {res['sets_copied']}."
        )

    def build_pending_proposal_cards(self, telegram_user_id: int) -> list[BotReply]:
        """Render all pending proposals for the athlete as DEC-09 3-part cards."""
        athlete_id = self._resolve_or_create_athlete(telegram_user_id)
        dash = self._api.get_dashboard(athlete_id)
        if not dash.get("has_profile"):
            return []
        cards: list[BotReply] = []
        for p in dash.get("proposals", []):
            cards.append(
                render_proposal_card(
                    proposal_ref=str(p["ref"]),
                    rule_id="D8" if "рациона" in str(p["title"]) else "D1",
                    confidence="high" if "высокая" in str(p["confidence_label"]) else "moderate",
                    action_text=str(p["action_text"]),
                    evidence_text=str(p["evidence_text"]),
                    caveat_text=str(p["caveat_text"]),
                    requires_confirmation=bool(p["requires_confirmation"]),
                    blocked_by_safety=bool(p["blocked_by_safety"]),
                )
            )
        return cards
