"""Gate 6A Golden Edge-Case Suite: SC-01 through SC-25 (T-06.2).

Covers AC-002 and all business rules BR-001 through BR-010 prior to DB (EP-07) and Telegram (EP-08).
"""

from __future__ import annotations

import unittest
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from engine.domain.catalog import load_canonical_catalog
from engine.domain.config import build_default_v1_0_0
from engine.domain.decisions.explainability import (
    audit_proposal_causal_hygiene,
    evaluate_confidence_level,
)
from engine.domain.decisions.guardrails import (
    apply_guardrail_vetos,
    evaluate_guardrails_and_modes,
)
from engine.domain.decisions.nutrition_rules import evaluate_d8_nutrition_adjustment
from engine.domain.decisions.plateau_deload import (
    evaluate_d5_plateau_detector,
    evaluate_d6_reactive_deload,
)
from engine.domain.decisions.training_rules import (
    evaluate_d1_starting_plan,
    evaluate_d2_quarantine_confirmation,
    evaluate_d3_load_autoregulation,
)
from engine.domain.math.e1rm import estimate_set_e1rm
from engine.domain.math.kalman_energy import init_kalman_state, kalman_daily_step
from engine.domain.math.training_load import (
    calculate_effective_weight,
    detect_mad_outlier,
    is_effective_set,
)
from engine.domain.models.observations import (
    AthleteProfile,
    BiologicalSex,
    ContextEventObs,
    ContextEventType,
    DailyBodyweightObs,
    DailyNutritionObs,
    DailyRecoverySubjectiveObs,
    NutritionGoal,
    NutritionMode,
    REDsScreeningObs,
    TrainingGoal,
    WorkoutSessionObs,
    WorkoutSetObs,
    build_daily_grid,
)
from engine.domain.models.state import (
    AnchorExerciseState,
    ChannelZone,
    ConfidenceLevel,
    DataQualityState,
    DecisionRuleID,
    EnergyBalanceState,
    NutritionOperationalMode,
    PersonalizationPhase,
    RecoveryChannelState,
    RecoveryDomainState,
    StrengthDomainState,
    TrainingOperationalMode,
)
from engine.domain.services.nutrition_engine import (
    NutritionEvaluationResult,
    compute_nutrition_floors,
    evaluate_nutrition_domain_state,
)
from engine.domain.services.recovery_monitor import evaluate_recovery_domain_state
from engine.domain.services.strength_state import (
    AnchorSeriesConfig,
    evaluate_strength_domain_state,
)
from engine.domain.services.training_planner import ProgressionScheme
from tests.markers import pytest


def _base_profile(
    *,
    age_years: int = 28,
    sex: BiologicalSex = BiologicalSex.MALE,
    weight_kg: float = 80.0,
    height_cm: float = 180.0,
    exp_months: int = 24,
    t_goal: TrainingGoal = TrainingGoal.POWERBUILDING,
    n_goal: NutritionGoal = NutritionGoal.FAT_LOSS,
    n_mode: NutritionMode = NutritionMode.FULL,
    freq: int = 4,
    is_pregnant: bool = False,
    has_ed: bool = False,
) -> AthleteProfile:
    return AthleteProfile(
        athlete_id=uuid4(),
        age_years=age_years,
        sex=sex,
        height_cm=height_cm,
        weight_kg=weight_kg,
        training_experience_months=exp_months,
        training_goal=t_goal,
        nutrition_goal=n_goal,
        nutrition_mode=n_mode,
        weekly_frequency=freq,
        recorded_at=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
        is_pregnant=is_pregnant,
        has_eating_disorder_history=has_ed,
    )


class TestGoldenEdgeCasesSC01toSC25(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = build_default_v1_0_0()
        self.catalog = load_canonical_catalog()
        self.as_of = date(2026, 5, 1)

    @pytest.mark.req("AC-002", "FR-008", "BR-005")
    def test_sc01_novice_8w_double_progression_no_rir_first_3w(self) -> None:
        prof = _base_profile(exp_months=2, t_goal=TrainingGoal.HYPERTROPHY, freq=3)
        plan, d1 = evaluate_d1_starting_plan(prof, self.as_of, self.catalog, self.cfg)
        self.assertEqual(plan.progression_scheme, ProgressionScheme.DOUBLE_PROGRESSION)
        self.assertEqual(plan.rir_optional_weeks, 3)
        d3 = evaluate_d3_load_autoregulation(
            prof.athlete_id,
            self.as_of,
            "barbell_bench_press",
            60.0,
            ProgressionScheme.DOUBLE_PROGRESSION,
            is_lower_body=False,
            config=self.cfg,
            achieved_top_of_rep_range=True,
            observed_rir=None,
        )
        self.assertEqual(dict(d3.parameters)["next_weight_kg"], 61.5)
        self.assertTrue(audit_proposal_causal_hygiene(d1)[1].passed)

    @pytest.mark.req("AC-002", "FR-009", "FR-014")
    def test_sc02_trained_12w_dup_rir_cut_full_macros(self) -> None:
        prof = _base_profile(exp_months=36, n_goal=NutritionGoal.FAT_LOSS, n_mode=NutritionMode.FULL)
        plan, _ = evaluate_d1_starting_plan(prof, self.as_of, self.catalog, self.cfg)
        self.assertEqual(plan.progression_scheme, ProgressionScheme.DUP_RIR_AUTOREGULATED)
        eb = EnergyBalanceState(
            as_of_date=self.as_of,
            weight_kg_mean=78.0,
            apparent_tdee_kcal=2600.0,
            p_ww=0.2,
            p_we=0.0,
            p_ee=85.0 * 85.0,
            forecast_w_14d_kg=77.0,
            forecast_w_28d_kg=76.0,
        )
        floors = compute_nutrition_floors(prof, 78.0, 2600.0, self.cfg)
        self.assertTrue(floors.fat_floor_check_enabled)
        ev = NutritionEvaluationResult(
            energy_balance=eb,
            floors=floors,
            active_nutrition_mode=NutritionMode.FULL,
            active_water_shift_context=False,
            carb_jump_dates=(),
            weight_obs_14d=12,
            nutrition_obs_14d=13,
            weekly_weight_change_pct=-0.65,
            calorie_reduction_blocked=False,
            auto_adjustment_frozen=False,
            reds_check_recommended=False,
        )
        d8 = evaluate_d8_nutrition_adjustment(
            prof, self.as_of, ev, NutritionOperationalMode.ACTIVE_ADAPTIVE, 2100.0, 165.0, 60.0, self.cfg
        )
        assert d8 is not None
        self.assertEqual(d8.action_code, "HOLD_CALORIES_ON_TARGET")

    @pytest.mark.req("AC-002", "BR-009")
    def test_sc03_phase0_day10_cold_start(self) -> None:
        prof = _base_profile()
        gr = evaluate_guardrails_and_modes(
            prof,
            self.as_of,
            RecoveryDomainState(self.as_of, ()),
            None,
            DataQualityState(self.as_of, 0.70, 0.70, 7, 7),
            self.cfg,
            days_tracked=10,
            completed_sessions=3,
        )
        self.assertEqual(gr.operational_modes.phase, PersonalizationPhase.PHASE_0_COLD_START)
        self.assertEqual(gr.operational_modes.training_mode, TrainingOperationalMode.COLD_START)
        self.assertEqual(gr.operational_modes.nutrition_mode, NutritionOperationalMode.COLD_START)

    @pytest.mark.req("AC-002", "BR-001")
    def test_sc04_completeness_42pct_abstention(self) -> None:
        prof = _base_profile()
        gr = evaluate_guardrails_and_modes(
            prof,
            self.as_of,
            RecoveryDomainState(self.as_of, ()),
            None,
            DataQualityState(self.as_of, 0.42, 0.45, 5, 5),
            self.cfg,
            days_tracked=30,
            completed_sessions=10,
        )
        self.assertEqual(gr.operational_modes.training_mode, TrainingOperationalMode.ABSTENTION)
        self.assertTrue(any(p.rule_id == DecisionRuleID.D9 for p in gr.veto_proposals))

    @pytest.mark.req("AC-002", "FR-014")
    def test_sc05_high_sigma_210_defers_d8(self) -> None:
        prof = _base_profile()
        eb = EnergyBalanceState(
            self.as_of, 80.0, 2500.0, 0.25, 0.0, 210.0 * 210.0, 79.5, 79.0
        )
        ev = NutritionEvaluationResult(
            eb,
            compute_nutrition_floors(prof, 80.0, 2500.0, self.cfg),
            NutritionMode.FULL,
            False,
            (),
            12,
            12,
            -0.2,
            False,
            False,
            False,
        )
        d8 = evaluate_d8_nutrition_adjustment(
            prof, self.as_of, ev, NutritionOperationalMode.ACTIVE_ADAPTIVE, 2100.0, 160.0, 60.0, self.cfg
        )
        assert d8 is not None
        self.assertEqual(d8.action_code, "DEFER_NUTRITION_ADJUSTMENT")

    @pytest.mark.req("AC-002", "BR-003")
    def test_sc06_25pct_missing_no_interpolation_widens_ci(self) -> None:
        start = date(2026, 4, 1)
        obs = {start + timedelta(days=i): 80.0 for i in range(12) if i % 4 != 0}
        grid = build_daily_grid(start, start + timedelta(days=11), obs)
        self.assertEqual(sum(1 for _, v in grid if v is None), 3)

        kf = init_kalman_state(80.0, 2500.0)
        step_obs = kalman_daily_step(kf, 2500.0, 80.0, self.cfg)
        step_miss = kalman_daily_step(step_obs.state, 2500.0, None, self.cfg)
        self.assertGreater(step_miss.state.tdee_sigma_kcal, step_obs.state.tdee_sigma_kcal)

    @pytest.mark.req("AC-002", "ALG-008")
    def test_sc07_weekend_mnar_low_confidence(self) -> None:
        conf = evaluate_confidence_level(
            shrinkage_weight=0.80,
            completeness_14d=0.71,
            config=self.cfg,
            tdee_sigma_kcal=95.0,
            weekend_mnar_flag=True,
        )
        self.assertEqual(conf, ConfidenceLevel.LOW)

    @pytest.mark.req("AC-002", "FR-011", "FR-015")
    def test_sc08_10d_pause_no_false_plateau_and_25d_pause_calibration_return(self) -> None:
        prof = _base_profile()
        anchor = AnchorExerciseState(
            "barbell_bench_press", uuid4(), 100.0, 2.5, 0.0, -0.2, 0.2, 0.0, False, 5, 8
        )
        self.assertIsNone(
            evaluate_d5_plateau_detector(
                prof, self.as_of, anchor, "chest", 12.0, 6.0, RecoveryDomainState(self.as_of, ()), 0.7, 10, self.cfg
            )
        )
        gr_25 = evaluate_guardrails_and_modes(
            prof,
            self.as_of,
            RecoveryDomainState(self.as_of, ()),
            None,
            DataQualityState(self.as_of, 0.80, 0.80, 10, 10, days_since_last_workout=25),
            self.cfg,
            days_tracked=70,
            completed_sessions=25,
        )
        self.assertTrue(gr_25.calibration_return_active)
        self.assertEqual(gr_25.operational_modes.training_mode, TrainingOperationalMode.COLD_START)

    @pytest.mark.req("AC-002", "BR-003")
    def test_sc09_gt4_mad_outlier_quarantined(self) -> None:
        outlier = detect_mad_outlier(220.0, [100.0, 101.0, 99.0, 100.5, 100.0], self.cfg)
        self.assertTrue(outlier.is_outlier)
        d2 = evaluate_d2_quarantine_confirmation(
            uuid4(), self.as_of, "barbell_bench_press", 220.0, 100.0, self.cfg
        )
        self.assertEqual(d2.action_code, "CONFIRM_OUTLIER_OBSERVATION")

    @pytest.mark.req("AC-002", "FR-002")
    def test_sc10_impossible_values_rejected(self) -> None:
        with self.assertRaises(ValueError):
            _base_profile(weight_kg=500.0)
        with self.assertRaises(ValueError):
            WorkoutSetObs(uuid4(), uuid4(), uuid4(), self.as_of, datetime(2026, 5, 1, tzinfo=UTC), "barbell_bench_press", 1, -10.0, 5)
        with self.assertRaises(ValueError):
            DailyRecoverySubjectiveObs(uuid4(), self.as_of, datetime(2026, 5, 1, tzinfo=UTC), sleep_quality=9)

    @pytest.mark.req("AC-002", "BR-004")
    def test_sc11_15_reps_no_e1rm_and_rir5_warmup_filtered(self) -> None:
        self.assertIsNone(estimate_set_e1rm(60.0, reps=15, rir=1.0, is_anchor=True, config=self.cfg))
        warmup_set = WorkoutSetObs(
            uuid4(),
            uuid4(),
            uuid4(),
            self.as_of,
            datetime(2026, 5, 1, 18, tzinfo=UTC),
            "barbell_bench_press",
            1,
            60.0,
            8,
            rir=5.0,
        )
        self.assertFalse(is_effective_set(warmup_set, self.cfg, relative_intensity=0.50))

    @pytest.mark.req("AC-002", "ALG-006")
    def test_sc12_carb_jump_150g_and_2kg_outlier_huber(self) -> None:
        prof = _base_profile()
        start = date(2026, 4, 1)
        nutr = [
            DailyNutritionObs(
                prof.athlete_id,
                start + timedelta(days=i),
                datetime(2026, 4, 1, 20, tzinfo=UTC) + timedelta(days=i),
                NutritionMode.FULL,
                2200.0 if i != 6 else 2800.0,
                160.0,
                65.0,
                220.0 if i != 6 else 370.0,
            )
            for i in range(8)
        ]
        bw = [
            DailyBodyweightObs(
                prof.athlete_id,
                start + timedelta(days=i),
                datetime(2026, 4, 1, 8, tzinfo=UTC) + timedelta(days=i),
                80.0 if i != 6 else 82.0,
            )
            for i in range(8)
        ]
        res = evaluate_nutrition_domain_state(prof, start + timedelta(days=7), bw, nutr, [], self.cfg)
        self.assertEqual(res.carb_jump_dates, (start + timedelta(days=6),))
        self.assertTrue(res.active_water_shift_context)

    @pytest.mark.req("AC-002", "ALG-006")
    def test_sc13_creatine_and_menstruation_expand_r0(self) -> None:
        kf = init_kalman_state(70.0, 2200.0)
        s_norm = kalman_daily_step(kf, 2200.0, 71.0, self.cfg, water_shift_context_active=False)
        s_ctx = kalman_daily_step(kf, 2200.0, 71.0, self.cfg, water_shift_context_active=True)
        self.assertGreater(s_ctx.effective_r_var or 0.0, s_norm.effective_r_var or 0.0)

    @pytest.mark.req("AC-002", "BR-003")
    def test_sc14_nutrition_epoch_and_anchor_series_epoch_isolation(self) -> None:
        prof = _base_profile()
        ep1, ep2 = uuid4(), uuid4()
        start = date(2026, 4, 1)
        s1 = WorkoutSessionObs(
            uuid4(),
            prof.athlete_id,
            start,
            datetime(2026, 4, 1, 18, tzinfo=UTC),
            60.0,
            (
                WorkoutSetObs(
                    uuid4(), uuid4(), prof.athlete_id, start, datetime(2026, 4, 1, 18, tzinfo=UTC),
                    "barbell_bench_press", 1, 100.0, 5, 1.0, True
                ),
            ),
        )
        s2 = WorkoutSessionObs(
            uuid4(),
            prof.athlete_id,
            start + timedelta(days=14),
            datetime(2026, 4, 15, 18, tzinfo=UTC),
            60.0,
            (
                WorkoutSetObs(
                    uuid4(), uuid4(), prof.athlete_id, start + timedelta(days=14),
                    datetime(2026, 4, 15, 18, tzinfo=UTC), "barbell_bench_press", 1, 90.0, 5, 1.0, True
                ),
            ),
        )
        st = evaluate_strength_domain_state(
            as_of_date=start + timedelta(days=14),
            sessions=[s1, s2],
            bodyweights=[
                DailyBodyweightObs(prof.athlete_id, start, datetime(2026, 4, 1, 8, tzinfo=UTC), 80.0),
                DailyBodyweightObs(prof.athlete_id, start + timedelta(days=14), datetime(2026, 4, 15, 8, tzinfo=UTC), 80.0),
            ],
            cardio_sessions=[],
            anchor_configs=[
                AnchorSeriesConfig("barbell_bench_press", ep2, epoch_started_on=start + timedelta(days=10))
            ],
            planned_weekly_frequency=3,
            fallback_bodyweight_kg=80.0,
            catalog=self.catalog,
            config=self.cfg,
        )
        self.assertEqual(st.anchors[0].anchor_series_epoch, ep2)
        self.assertEqual(st.anchors[0].sample_count, 1)

    @pytest.mark.req("AC-002", "BR-008")
    def test_sc15_low_reported_kcal_stable_weight_underreporting_blocks_cut(self) -> None:
        prof = _base_profile(n_goal=NutritionGoal.FAT_LOSS)
        start = date(2026, 4, 1)
        bw = [
            DailyBodyweightObs(prof.athlete_id, start + timedelta(days=i), datetime(2026, 4, 1, 8, tzinfo=UTC) + timedelta(days=i), 80.0)
            for i in range(14)
        ]
        nutr = [
            DailyNutritionObs(prof.athlete_id, start + timedelta(days=i), datetime(2026, 4, 1, 20, tzinfo=UTC) + timedelta(days=i), NutritionMode.FULL, 1500.0, 150.0, 55.0, 100.0)
            for i in range(14)
        ]
        res = evaluate_nutrition_domain_state(prof, start + timedelta(days=13), bw, nutr, [], self.cfg)
        self.assertTrue(res.energy_balance.underreporting_suspect_flag)
        self.assertTrue(res.calorie_reduction_blocked)

    @pytest.mark.req("AC-002", "BR-001", "BR-008")
    def test_sc16_involuntary_loss_in_surplus_freezes_and_flags_reds(self) -> None:
        prof = _base_profile(n_goal=NutritionGoal.MUSCLE_GAIN)
        start = date(2026, 4, 1)
        bw = [
            DailyBodyweightObs(prof.athlete_id, start + timedelta(days=i), datetime(2026, 4, 1, 8, tzinfo=UTC) + timedelta(days=i), 80.0 - 0.15 * i)
            for i in range(14)
        ]
        nutr = [
            DailyNutritionObs(prof.athlete_id, start + timedelta(days=i), datetime(2026, 4, 1, 20, tzinfo=UTC) + timedelta(days=i), NutritionMode.FULL, 3100.0, 170.0, 85.0, 415.0)
            for i in range(14)
        ]
        res = evaluate_nutrition_domain_state(prof, start + timedelta(days=13), bw, nutr, [], self.cfg, initial_tdee_prior_kcal=2600.0)
        self.assertTrue(res.energy_balance.scale_contradiction_flag)
        self.assertTrue(res.auto_adjustment_frozen)
        self.assertTrue(res.reds_check_recommended)

    @pytest.mark.req("AC-002", "FR-011", "FR-013")
    def test_sc17_rising_e1rm_with_two_red_r4_channels_triggers_deload(self) -> None:
        aid = uuid4()
        st = StrengthDomainState(
            self.as_of,
            (AnchorExerciseState("barbell_back_squat", uuid4(), 140.0, 3.0, 0.8, 0.4, 1.2, 0.0, False, 0, 10),),
            (),
            (("quads", 14.0),),
            0.95,
        )
        rec = RecoveryDomainState(
            self.as_of,
            (
                RecoveryChannelState("fatigue", 1.0, 1.2, 3.8, 0.4, -2.2, 0.6, ChannelZone.RED, 6),
                RecoveryChannelState("stress", 1.0, 1.3, 3.7, 0.4, -2.0, 0.6, ChannelZone.RED, 5),
            ),
        )
        d6 = evaluate_d6_reactive_deload(aid, self.as_of, st, rec, self.cfg)
        self.assertIsNotNone(d6)
        assert d6 is not None
        self.assertTrue(dict(d6.parameters)["block_volume_increase"])

    @pytest.mark.req("AC-002", "FR-011", "BR-002")
    def test_sc18_isolated_hrv_drop_with_rising_strength_no_deload(self) -> None:
        aid = uuid4()
        st = StrengthDomainState(
            self.as_of,
            (AnchorExerciseState("barbell_back_squat", uuid4(), 140.0, 3.0, 0.8, 0.4, 1.2, 0.0, False, 0, 10),),
            (),
            (("quads", 14.0),),
            0.95,
        )
        rec = RecoveryDomainState(
            self.as_of,
            (
                RecoveryChannelState("hrv_ln_rmssd", 3.2, 3.3, 4.1, 0.2, -2.3, 0.6, ChannelZone.RED, 6),
                RecoveryChannelState("fatigue", 4.0, 4.0, 4.0, 0.5, 0.0, 0.6, ChannelZone.GREEN, 7),
                RecoveryChannelState("sleep_quality", 4.0, 4.0, 4.0, 0.5, 0.0, 0.6, ChannelZone.GREEN, 7),
            ),
        )
        self.assertIsNone(evaluate_d6_reactive_deload(aid, self.as_of, st, rec, self.cfg))

    @pytest.mark.req("AC-002", "FR-013")
    def test_sc19_subjective_sleep_quality_1_overrides_7_5h_tst(self) -> None:
        aid = uuid4()
        start = date(2026, 3, 1)
        obs = [
            DailyRecoverySubjectiveObs(
                aid,
                start + timedelta(days=i),
                datetime(2026, 3, 1, 8, tzinfo=UTC) + timedelta(days=i),
                sleep_hours=7.5,
                sleep_quality=4 if i < 30 else 1,
            )
            for i in range(36)
        ]
        rec = evaluate_recovery_domain_state(start + timedelta(days=35), obs, self.cfg)
        sq = next(c for c in rec.channels if c.channel_name == "sleep_quality")
        self.assertEqual(sq.zone, ChannelZone.RED)

    @pytest.mark.req("AC-002", "BR-001")
    def test_sc20_hard_abstention_triggers(self) -> None:
        for prof in (
            _base_profile(age_years=17),
            _base_profile(weight_kg=59.5, height_cm=180.0),
            _base_profile(is_pregnant=True),
            _base_profile(has_ed=True),
        ):
            gr = evaluate_guardrails_and_modes(
                prof, self.as_of, RecoveryDomainState(self.as_of, ()), None,
                DataQualityState(self.as_of, 0.9, 0.9, 12, 12), self.cfg, 60, 24
            )
            self.assertEqual(gr.operational_modes.nutrition_mode, NutritionOperationalMode.HARD_ABSTENTION)

    @pytest.mark.req("AC-002", "BR-001")
    def test_sc21_reds_cluster_pause_stabilization(self) -> None:
        prof = _base_profile()
        reds = REDsScreeningObs(uuid4(), prof.athlete_id, self.as_of, datetime(2026, 5, 1, tzinfo=UTC), positive_flags_count=2)
        gr = evaluate_guardrails_and_modes(
            prof, self.as_of, RecoveryDomainState(self.as_of, ()), None,
            DataQualityState(self.as_of, 0.9, 0.9, 12, 12), self.cfg, 60, 24, latest_reds_screening=reds
        )
        self.assertEqual(gr.operational_modes.nutrition_mode, NutritionOperationalMode.REDS_PAUSE_STABILIZATION)
        self.assertEqual(len(apply_guardrail_vetos([], gr)), 1)

    @pytest.mark.req("AC-002", "BR-001", "BR-006")
    def test_sc22_joint_pain_6_of_10_once_and_twice(self) -> None:
        prof = _base_profile()
        gr1 = evaluate_guardrails_and_modes(
            prof, self.as_of, RecoveryDomainState(self.as_of, (), joint_pain_alert_count_7d=1), None,
            DataQualityState(self.as_of, 0.9, 0.9, 12, 12), self.cfg, 60, 24
        )
        self.assertEqual(gr1.operational_modes.training_mode, TrainingOperationalMode.SAFETY_RESTRICTED)
        self.assertFalse(gr1.deload_required_by_pain)

        gr2 = evaluate_guardrails_and_modes(
            prof, self.as_of, RecoveryDomainState(self.as_of, (), joint_pain_alert_count_7d=2), None,
            DataQualityState(self.as_of, 0.9, 0.9, 12, 12), self.cfg, 60, 24
        )
        self.assertEqual(gr2.operational_modes.training_mode, TrainingOperationalMode.SAFETY_RESTRICTED)
        self.assertTrue(gr2.deload_required_by_pain)

    @pytest.mark.req("AC-002", "FR-009")
    def test_sc23_single_night_5_5h_sleep_only_rpe_warning(self) -> None:
        aid = uuid4()
        obs = [DailyRecoverySubjectiveObs(aid, self.as_of, datetime(2026, 5, 1, 8, tzinfo=UTC), sleep_hours=5.5)]
        rec = evaluate_recovery_domain_state(self.as_of, obs, self.cfg)
        self.assertTrue(rec.acute_sleep_deprivation_flag)
        # No deload triggered on single night
        st = StrengthDomainState(self.as_of, (), (), (), 0.9)
        self.assertIsNone(evaluate_d6_reactive_deload(aid, self.as_of, st, rec, self.cfg))
        d3 = evaluate_d3_load_autoregulation(
            aid, self.as_of, "barbell_bench_press", 100.0, ProgressionScheme.DUP_RIR_AUTOREGULATED,
            False, self.cfg, observed_rir=2.0, target_rir=2.0, acute_sleep_deprivation_flag=True
        )
        self.assertTrue(dict(d3.parameters)["acute_sleep_warning"])

    @pytest.mark.req("AC-002", "ALG-001")
    def test_sc24_streetlifting_weff_recalculated_on_bw_drop_80_to_76(self) -> None:
        pullup = self.catalog.get("weighted_pull_up")
        assert pullup is not None
        w80 = calculate_effective_weight(external_weight_kg=25.0, bodyweight_kg=80.0, k_bw=pullup.k_bw)
        w76 = calculate_effective_weight(external_weight_kg=25.0, bodyweight_kg=76.0, k_bw=pullup.k_bw)
        self.assertLess(w76, w80)
        self.assertAlmostEqual(w80 - w76, pullup.k_bw * 4.0, places=4)

    @pytest.mark.req("AC-002", "BR-005", "FR-011")
    def test_sc25_stagnation_at_19_weekly_and_12_session_sets_rotates_without_cap_breach(self) -> None:
        prof = _base_profile(exp_months=24)
        stagnant = AnchorExerciseState(
            "barbell_bench_press", uuid4(), 110.0, 2.5, 0.0, -0.2, 0.2, 0.5, False, 5, 10
        )
        d5 = evaluate_d5_plateau_detector(
            prof, self.as_of, stagnant, "chest", 19.0, 12.0,
            RecoveryDomainState(self.as_of, ()), 0.9, 2, self.cfg
        )
        assert d5 is not None
        self.assertEqual(d5.action_code, "PLATEAU_BRANCH_ROTATION")
        self.assertTrue(dict(d5.parameters)["volume_cap_respected"])


if __name__ == "__main__":
    unittest.main()
