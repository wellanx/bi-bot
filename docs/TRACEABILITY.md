# Матрица прослеживаемости требований (`TRACEABILITY.md`)

> **Автогенерация (`T-01.2`):** файл формируется скриптом `scripts/generate_traceability.py` по маркерам `@pytest.mark.req(...)`.
> **Покрытие автотестами:** MVP `21/31` (67.7%), всего `21/34`.

| SRS / ADR ID | Краткое содержание | Архитектура (`M*` / `ADR-*`) | Задачи бэклога (`T-*`) | Тесты (`@pytest.mark.req`) | Статус |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FR-001** | Профиль, стратификация, RMR, ИМТ | `M1`, `M11` | `T-02.1`, `T-04.2`, `T-07.4`, `T-08.4` | `tests/unit/test_domain_observations.py::TestProfileAndMetrics::test_invalid_profile_bounds_rejected`, `tests/unit/test_domain_observations.py::TestProfileAndMetrics::test_profile_stratification_and_reduced_precision_flags` (+1) | `Covered` |
| **FR-002** | Учёт тренировок, $W_{\text{eff}}$, $>4$ MAD | `M2`, `M10`, `ADR-004` | `T-02.3`, `T-03.1`, `T-08.3` | `tests/unit/test_domain_observations.py::TestRawObservationsAndConstraints::test_workout_set_and_session_validation`, `tests/unit/test_exercise_catalog.py::TestExerciseCatalog::test_canonical_catalog_loads_and_enforces_alpha_and_kbw_invariants` (+5) | `Covered` |
| **FR-003** | Два режима питания (`basic`/`full`) | `M4`, `M11` | `T-02.1`, `T-04.4` | `tests/unit/test_domain_observations.py::TestRawObservationsAndConstraints::test_nutrition_basic_vs_full_mode_flags` | `Covered` |
| **FR-004** | Чек-ины (1–5 / 0–10), кардио, контекст | `M6`, `M10` | `T-02.1`, `T-04.3`, `T-08.4` | `tests/unit/test_domain_observations.py::TestRawObservationsAndConstraints::test_recovery_scales_and_forbidden_metrics_absent` | `Covered` |
| **FR-005** | Сетка без интерполяции, эпохи | `M11`, `ADR-004`, `ADR-006` | `T-02.1`, `T-03.3`, `T-07.2` | `tests/unit/test_domain_observations.py::TestRawObservationsAndConstraints::test_daily_grid_no_hidden_interpolation_and_epochs` | `Covered` |
| **FR-006** | Импорт носимых устройств `[v1.5+]` | `M9`, `ADR-006` | `T-09.1`, `T-09.2` | — *(цель: Contract + `SC-18`, `SC-19`)* | `Planned (v1.5+)` |
| **FR-007** | Двухуровневое силовое состояние | `M2`, `M7` | `T-02.2`, `T-03.2`, `T-04.1` | `tests/unit/test_domain_state.py::TestDomainStateDTOs::test_five_domain_snapshot_construction_and_no_composite_readiness` | `Covered` |
| **FR-008** | Генератор стартового плана (`D1`) | `M3` | `T-04.2`, `T-05.2` | — *(цель: Unit + `SC-01`)* | `Planned` |
| **FR-009** | Тактическая авторегуляция весов (`D3`) | `M3`, `M8` | `T-05.2` | — *(цель: Parametrized + `AC-005`)* | `Planned` |
| **FR-010** | Титрация объёма (`D4`) и циклы (`D7`) | `M3`, `M8` | `T-04.2`, `T-05.2` | — *(цель: Unit + `SC-25`)* | `Planned` |
| **FR-011** | Плато (`D5`) и реактивный deload (`D6`) | `M7`, `M8` | `T-03.4`, `T-05.3` | — *(цель: Unit + `AC-004`)* | `Planned` |
| **FR-012** | Тейпер и силовой пресет `[v1.5+]` | `M3`, `M8` | `T-09.4` | — *(цель: Unit)* | `Planned (v1.5+)` |
| **FR-013** | Многомерный мониторинг R4 (MAA) | `M6` | `T-03.3`, `T-04.3`, `T-08.6` | `tests/unit/test_domain_state.py::TestDomainStateDTOs::test_five_domain_snapshot_construction_and_no_composite_readiness` | `Covered` |
| **FR-014** | Калман `[MVP]` / Hall-EKF `[v1.5+]` и `D8` | `M5`, `M8` | `T-03.5`, `T-04.4`, `T-05.4`, `T-09.3` | `tests/unit/test_domain_state.py::TestDomainStateDTOs::test_energy_balance_rejects_non_psd_covariance` | `Covered` |
| **FR-015** | Барьер безопасности, REDs, режимы (`D9`) | `M8`, `ADR-005` | `T-05.1`, `T-08.4` | `tests/unit/test_domain_state.py::TestDomainStateDTOs::test_five_domain_snapshot_construction_and_no_composite_readiness` | `Covered` |
| **FR-016** | `BDLM-AR` + FDR и микроэксперименты `[v2]` | `M7`, `M8` | `T-10.1`, `T-10.2` | — *(цель: Simulation (`AC-008`))* | `Planned (v2)` |
| **FR-017** | Уверенность, 3-частные объяснения, аудит | `M8`, `M11`, `ADR-005` | `T-05.5`, `T-07.3`, `T-07.5`, `T-08.5` | `tests/unit/test_domain_state.py::TestDomainStateDTOs::test_decision_proposal_requires_three_part_explanation_and_d9_veto` | `Covered` |
| **BR-001** | Безусловный приоритет безопасности | `M8`, `ADR-005` | `T-05.1` | — *(цель: Hypothesis + `AC-002`)* | `Planned` |
| **BR-002** | Запрет невалидных метрик и композитов | `M6`, `M9`, `M11` | `T-02.2`, `T-04.3`, `T-07.1`, `T-09.1` | `tests/unit/test_domain_observations.py::TestRawObservationsAndConstraints::test_recovery_scales_and_forbidden_metrics_absent`, `tests/unit/test_domain_state.py::TestDomainStateDTOs::test_five_domain_snapshot_construction_and_no_composite_readiness` | `Covered` |
| **BR-003** | Без интерполяции, $>4$ MAD, эпохи | `M2`, `M11`, `ADR-004`, `ADR-006` | `T-03.1`, `T-07.2`, `T-09.1` | `tests/unit/test_domain_observations.py::TestRawObservationsAndConstraints::test_daily_grid_no_hidden_interpolation_and_epochs`, `tests/unit/test_training_load.py::TestTrainingLoadALG001::test_mad_outlier_detector_sc09_and_zero_mad_safety` | `Covered` |
| **BR-004** | Границы валидности $\widehat{\text{e1RM}}$ | `M7` | `T-03.2` | — *(цель: Unit + Hypothesis + `SC-11`)* | `Planned` |
| **BR-005** | Лимиты объёма и компоновки | `M2`, `M3` | `T-02.3`, `T-04.1`, `T-04.2` | `tests/unit/test_exercise_catalog.py::TestExerciseCatalog::test_canonical_catalog_loads_and_enforces_alpha_and_kbw_invariants`, `tests/unit/test_exercise_catalog.py::TestExerciseCatalog::test_invalid_alpha_rejected` (+1) | `Covered` |
| **BR-006** | Блок прогрессии при дефиците/боли | `M8` | `T-05.1`, `T-05.2` | — *(цель: Unit + `SC-22`)* | `Planned` |
| **BR-007** | Deload без полной отмены тренировок | `M3`, `M8` | `T-04.2`, `T-05.3` | — *(цель: Unit)* | `Planned` |
| **BR-008** | Полы питания и флаг недоучёта | `M4`, `M8` | `T-04.4`, `T-05.4` | — *(цель: Hypothesis + `SC-15`)* | `Planned` |
| **BR-009** | Фазовые ворота персонализации (0–3) | `M8` | `T-05.2`–`T-05.4`, `T-10.1` | `tests/unit/test_domain_state.py::TestDomainStateDTOs::test_five_domain_snapshot_construction_and_no_composite_readiness` | `Covered` |
| **BR-010** | Гибридная автономность и `causal_lint` | `M8`, `M10`, `ADR-005` | `T-05.5`, `T-07.1`, `T-08.5` | `tests/unit/test_domain_state.py::TestDomainStateDTOs::test_decision_proposal_requires_three_part_explanation_and_d9_veto` | `Covered` |
| **NFR-001** | Детерминизм расчётов | `M8`, `M11`, `ADR-004` | `T-07.3` | — *(цель: Unit + Replay)* | `Planned` |
| **NFR-002** | Аудируемость и трассировка требований | `M11`, CI | `T-01.2`, `T-07.3` | `tests/tooling/test_traceability_generator.py::TestTraceabilityGenerator::test_check_mode_passes_when_matrix_is_synced`, `tests/tooling/test_traceability_generator.py::TestTraceabilityGenerator::test_extracts_function_and_class_markers` (+1) | `Covered` |
| **NFR-004** | Устойчивость к пропускам и MAD=0 | `M5`, `M7` | `T-03.3`, `T-03.5` | `tests/unit/test_training_load.py::TestTrainingLoadALG001::test_mad_outlier_detector_sc09_and_zero_mad_safety` | `Covered` |
| **NFR-005** | Изоляция доменного ядра от БД и UI | `ADR-001` | `T-01.1` | `tests/architecture/test_domain_isolation.py::TestDomainIsolation::test_checker_allows_pure_domain_code`, `tests/architecture/test_domain_isolation.py::TestDomainIsolation::test_checker_rejects_direct_system_clock_calls` (+3) | `Covered` |
| **ADR-001** | Модульный монолит с изоляцией `domain/` | `M1`–`M11` | `T-01.1` | `tests/architecture/test_domain_isolation.py::TestDomainIsolation::test_checker_allows_pure_domain_code`, `tests/architecture/test_domain_isolation.py::TestDomainIsolation::test_checker_rejects_direct_system_clock_calls` (+3) | `Covered` |
| **ADR-002** | PostgreSQL-only стек без Redis/Celery | `M11`, Docker | `T-01.1`, `T-07.1`, `T-07.6` | `tests/architecture/test_domain_isolation.py::TestDomainIsolation::test_docker_compose_follows_adr_002` | `Covered` |
| **ADR-003** | Версионируемый `AlgorithmVersion` без хардкода | `M5`, `M7`, `M8` | `T-01.1`, `T-02.4` | `tests/unit/test_algorithm_version.py::TestAlgorithmVersionSet::test_duplicate_keys_rejected`, `tests/unit/test_algorithm_version.py::TestAlgorithmVersionSet::test_serialization_and_digest_are_deterministic` (+1) | `Covered` |
