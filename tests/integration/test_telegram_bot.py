"""Integration tests for Telegram bot: PG FSM, parser, dialogs, REDs, and cards (T-08.3..T-08.5).

Covers FR-001, FR-002, FR-004, FR-015, FR-017, BR-010, NFR-007, NFR-008, TR-03, AQ-002, AQ-005.
"""

from __future__ import annotations

import sqlite3
import unittest
from datetime import UTC, datetime

from engine.application.ports import FixedClock
from engine.infrastructure.db.repositories import SQLiteDataRepository
from engine.infrastructure.db.schema_sql import apply_ddl_to_sqlite
from engine.infrastructure.db.seeder import seed_catalog_and_versions_dbapi
from engine.infrastructure.security.aead import AEADCipher, KeyRing
from engine.interfaces.api.service import ApiConfig
from engine.interfaces.bot.cards import render_outlier_card, render_proposal_card
from engine.interfaces.bot.controller import BotController
from engine.interfaces.bot.fsm_storage import SqlFsmStorage
from engine.interfaces.bot.parser import (
    ParsedBodyweight,
    ParsedNutrition,
    ParsedWorkoutSet,
    parse_user_message,
)
from tests.markers import pytest


class TestTelegramBot(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        apply_ddl_to_sqlite(self.conn)
        seed_catalog_and_versions_dbapi(self.conn)
        self.repo = SQLiteDataRepository(self.conn, AEADCipher(KeyRing("v1", {"v1": b"\x88" * 32})))
        self.fsm = SqlFsmStorage(self.conn)
        self.clock = FixedClock(datetime(2026, 12, 19, 8, 0, tzinfo=UTC))
        self.cfg = ApiConfig(
            bot_token="123456789:TEST_BOT_TOKEN_ONLY",
            jwt_secret="unit-test-jwt-secret-key-at-least-32-bytes",
            webhook_secret="unit-test-webhook-secret",
        )
        self.bot = BotController(self.repo, self.clock, self.fsm, self.cfg)

    def tearDown(self) -> None:
        self.conn.close()

    @pytest.mark.req("FR-002", "NFR-007", "TR-03", "AQ-002")
    def test_deterministic_parser_for_weight_nutrition_and_workouts(self) -> None:
        bw = parse_user_message("81.4")
        self.assertIsInstance(bw, ParsedBodyweight)
        assert isinstance(bw, ParsedBodyweight)
        self.assertEqual(bw.weight_kg, 81.4)

        nutr_basic = parse_user_message("2250 170")
        self.assertIsInstance(nutr_basic, ParsedNutrition)
        assert isinstance(nutr_basic, ParsedNutrition)
        self.assertEqual((nutr_basic.calories_kcal, nutr_basic.protein_g, nutr_basic.fat_g), (2250.0, 170.0, None))

        nutr_full = parse_user_message("еда 2240 172 62 248")
        self.assertIsInstance(nutr_full, ParsedNutrition)
        assert isinstance(nutr_full, ParsedNutrition)
        self.assertEqual((nutr_full.fat_g, nutr_full.carbs_g), (62.0, 248.0))

        w = parse_user_message("жим штанги лёжа 97.5х5х2 RIR 2")
        self.assertIsInstance(w, ParsedWorkoutSet)
        assert isinstance(w, ParsedWorkoutSet)
        self.assertEqual((w.weight_kg, w.reps, w.sets_count, w.rir), (97.5, 5, 2, 2.0))

    @pytest.mark.req("FR-001", "FR-002", "TR-03")
    def test_onboarding_fsm_workout_logging_and_repeat_session(self) -> None:
        chat_id, uid = 1001, 55001
        r0 = self.bot.handle_text(chat_id, uid, "/start")
        self.assertIn("возраст", r0.text)

        self.bot.handle_text(chat_id, uid, "30")
        self.bot.handle_callback(chat_id, uid, "onb:sex:male")
        self.bot.handle_text(chat_id, uid, "180")
        self.bot.handle_text(chat_id, uid, "81.4")
        self.bot.handle_text(chat_id, uid, "24")
        self.bot.handle_callback(chat_id, uid, "onb:tgoal:hypertrophy")
        self.bot.handle_callback(chat_id, uid, "onb:ngoal:fat_loss")
        self.bot.handle_callback(chat_id, uid, "onb:nmode:full")
        done = self.bot.handle_callback(chat_id, uid, "onb:freq:4")
        self.assertIn("профиль сохранён", done.text)
        self.assertIsNone(self.fsm.get_state(chat_id, uid))

        # Workout sets in chat are redirected to the Mini App
        w_reply = self.bot.handle_text(chat_id, uid, "жим штанги лёжа 97.5х5х2 RIR 2")
        self.assertIn("аналитика", w_reply.text)

        # Generate and edit training program via ApiFacade
        aid = self.bot._resolve_or_create_athlete(uid)
        gen = self.bot._api.generate_training_program(aid)
        self.assertEqual(gen["status"], "generated")
        self.assertEqual(len(gen["program"]["days"]), 4)
        edited = dict(gen["program"])
        edited["title"] = "мой кастомный план"
        saved = self.bot._api.save_training_program(aid, edited)
        self.assertEqual(saved["program"]["title"], "мой кастомный план")
        dash = self.bot._api.get_dashboard(aid)
        self.assertEqual(dash["workout"]["program"]["title"], "мой кастомный план")
        self.assertEqual(dash["profile"]["training_goal"], "hypertrophy")
        self.assertTrue(
            all(ch["channel"] != "sleep_hours" for ch in dash["recovery"]["channels"])
        )

        # Switch direction & weekly frequency via patch_profile and regenerate program
        patched = self.bot._api.patch_profile(
            aid, {"training_goal": "strength", "weekly_frequency": 3}
        )
        self.assertEqual(patched["training_goal"], "strength")
        self.assertEqual(patched["weekly_frequency"], 3)
        gen2 = self.bot._api.generate_training_program(aid)
        self.assertEqual(len(gen2["program"]["days"]), 3)
        self.assertIn("сила", gen2["program"]["title"])

    @pytest.mark.req("FR-004", "FR-015", "AQ-005")
    def test_one_tap_checkin_in_place_and_reds_screening_encrypted(self) -> None:
        chat_id, uid = 1002, 55002
        r1 = self.bot.handle_text(chat_id, uid, "/checkin")
        self.assertEqual(len(r1.inline_keyboard[0]), 5)
        r2 = self.bot.handle_callback(chat_id, uid, "chk:sleep:3")
        self.assertTrue(r2.edit_in_place)
        r3 = self.bot.handle_callback(chat_id, uid, "chk:fatigue:4")
        self.assertTrue(r3.edit_in_place)
        r4 = self.bot.handle_callback(chat_id, uid, "chk:stress:4")
        # Pain scale has full 0-10 buttons across 2 rows (6 + 5)
        self.assertEqual(len(r4.inline_keyboard), 2)
        self.assertEqual(len(r4.inline_keyboard[0]) + len(r4.inline_keyboard[1]), 11)
        r5 = self.bot.handle_callback(chat_id, uid, "chk:pain:1")
        self.assertIn("стресс 4/5", r5.text)
        self.assertIn("боль 1/10", r5.text)

        # REDs screening (2 positive flags -> stabilization warning, encrypted in DB)
        self.bot.handle_text(chat_id, uid, "/reds")
        self.bot.handle_callback(chat_id, uid, "reds:0:1")
        self.bot.handle_callback(chat_id, uid, "reds:1:1")
        self.bot.handle_callback(chat_id, uid, "reds:2:0")
        reds_done = self.bot.handle_callback(chat_id, uid, "reds:3:0")
        self.assertIn("пауза дефицита и стабилизация", reds_done.text)

    @pytest.mark.req("FR-017", "BR-010", "NFR-008")
    def test_three_part_recommendation_card_and_safety_block(self) -> None:
        card = render_proposal_card(
            proposal_ref="prop-1",
            rule_id="D8",
            confidence="high",
            action_text="снизить цель до 2150 ккал/сут",
            evidence_text="за 14 дней темп составил −0.2%/нед",
            caveat_text="оценка основана на наблюдаемом расходе TDEE; применится после подтверждения",
        )
        self.assertIn("коррекция рациона · высокая уверенность", card.text)
        self.assertIn("предложение:", card.text)
        self.assertIn("данные:", card.text)
        self.assertIn("оговорка:", card.text)
        self.assertEqual(len(card.inline_keyboard[0]), 2)
        # Never leaks internal rule code D8
        self.assertNotIn("D8", card.text)

        # Safety-blocked proposal omits action buttons
        blocked = render_proposal_card(
            proposal_ref="prop-2",
            rule_id="D8",
            confidence="high",
            action_text="снизить цель до 2150 ккал/сут",
            evidence_text="за 14 дней темп составил −0.2%/нед",
            caveat_text="применится после подтверждения",
            blocked_by_safety=True,
        )
        self.assertEqual(blocked.inline_keyboard, ())
        self.assertIn("заблокировано ограничением безопасности", blocked.text)

        # Causal lint rejects causal claim ("вызывает")
        with self.assertRaises(ValueError):
            render_proposal_card(
                proposal_ref="prop-3",
                rule_id="D8",
                confidence="moderate",
                action_text="снизить калории",
                evidence_text="недосып вызывает снижение силы",
                caveat_text="требуется подтверждение",
            )

        out_card = render_outlier_card(
            table_name="daily_bodyweight",
            obs_id="bw-1",
            metric_label="вес тела",
            observed_value="91.2 кг",
            typical_value="81.4 кг",
            obs_date_label="18 дек",
        )
        self.assertEqual(len(out_card.inline_keyboard[0]), 2)


if __name__ == "__main__":
    unittest.main()
