# Техническая архитектура системы (`ARCHITECTURE.md` / ADD)

**Статус:** Архитектурный проект подготовлен (ADR зафиксированы в `docs/DECISIONS.md`; допущения `AQ-001`–`AQ-005` вынесены на финальное подтверждение).

---

## 1. Архитектурный стиль (`ADR-001`)
**Модульный монолит с гексагональным разделением (Ports & Adapters)** в одном репозитории и одном Docker Compose стеке:
1. **`src/engine/domain/` (Pure Domain & Math Core):** чистые функции расчёта (`ALG-001`–`ALG-008`), `Guardrails (D9)` и движок правил (`D1`–`D10`). **Нулевые зависимости** от PostgreSQL, SQLAlchemy, FastAPI, aiogram и системных часов.
2. **`src/engine/application/` (Application & Pipeline):** 8-этапный оркестратор, детерминированный режим `Replay`, порты (`DataRepositoryPort`, `Clock`, `ExternalImportAdapterPort`), прикладные сервисы (профиль, подтверждения, верификация, экспорт/удаление).
3. **`src/engine/infrastructure/` (Infrastructure):** PostgreSQL 16 + SQLAlchemy 2.x + Alembic, прикладное шифрование чувствительных полей, легковесный воркер-планировщик с `pg_advisory_lock` (`ADR-002`), адаптеры трекеров `[v1.5+]`.
4. **`src/engine/interfaces/` (Delivery):** тонкие адаптеры Telegram-бота (`aiogram 3.x`) и REST API (`FastAPI`) + легковесный веб-дашборд (`web/`).

---

## 2. Декомпозиция на 11 модулей (`M1`–`M11`)

| Модуль | Слой | Ответственность |
| :--- | :--- | :--- |
| **M1 `profile`** | App + Domain | Онбординг, стратификация, RMR/ИМТ, эпохи источников, GDPR экспорт/удаление. |
| **M2 `workouts`** | Domain + App | Парсинг подходов, $W_{\text{eff}}$, отсев разминок, карантин $>4$ MAD, $V_{m,w}$, кардио-интерференция. |
| **M3 `training_cycles`** | Domain + App | Стартовый план (`D1`), 4–6-нед. блоки, якоря (8–12 нед.), прогрессия (`D3`), титрация (`D4`), deload/тейпер (`D6`), адаптация (`D7`). |
| **M4 `nutrition`** | Domain + App | Режимы КБЖУ (`basic`/`full`), полы белка/жиров, скачки углеводов $>100$ г, скрининг REDs CAT2. |
| **M5 `energy_balance`** | Pure Core | Робастный 2-state фильтр Калмана (`[MVP]`) и Hall-Coupled EKF (`[v1.5+]`) в форме Джозефа, прогнозы 14/28 дн. |
| **M6 `recovery`** | Pure Core + App | Многомерный профиль MAA: независимые острые (1–2 дн.) и хронические (7 дн. z-каналы) срезы. |
| **M7 `analytics_stats`** | Pure Core | $\widehat{\text{e1RM}} \pm \sigma$, медиана/MAD, байесовское сжатие, Тейл–Сен, CUSUM, PELT (`ruptures`), `BDLM-AR` + FDR (`[v2]`). |
| **M8 `decision_engine`** | Pure Core + Orch | `Guardrails (D9)` (Приоритет №1), конечные автоматы режимов, правила `D1–D10`, уверенность `R10`, `causal_lint`, верификация. |
| **M9 `external_import`** `[v1.5+]` | Infrastructure | Коннекторы Apple Health / Health Connect / Garmin / Oura / WHOOP + жёсткий санитайзер `BR-002`. |
| **M10 `interfaces`** | Delivery | Telegram-бот (`aiogram`, PG FSM, парсер без LLM) и REST API (`FastAPI`, WebApp JWT) + веб-дашборд. |
| **M11 `storage`** | Infrastructure | Репозитории PostgreSQL с обязательным `athlete_id` и временной отсечкой `as_of_date` + `input_cutoff_ts`. |

---

## 3. Модель данных и воспроизводимость (`ADR-004`, `ADR-006`)

Схема PostgreSQL физически разделена на три слоя:
1. **Справочники и версии:** `athletes`, `athlete_profile_history`, `data_source_epochs` (эпохи трекеров и точности учёта пищи), `exercises` (`k_bw`, `k_bw_evidence_status`), `exercise_muscle_weights` (`CHECK (weight_alpha IN (0.5, 1.0))`), `algorithm_versions` (`semver`, `params_json`, `evidence_status`).
2. **Исходные данные (`Raw`, append-only, без скрытой интерполяции):** `workout_sessions`, `workout_sets` (`qc_status`), `daily_bodyweight`, `daily_nutrition`, `daily_recovery_subjective` (строгие `CHECK` 1–5 и 0–10), `cardio_sessions` (без поля калорий), `context_events`, `reds_screenings` (`answers_encrypted`), `wearable_daily_metrics` `[v1.5+]` (физически без калорий, фаз сна и readiness score).
3. **Вычисляемые, прогнозируемые данные и аудит:** `calculation_runs` (`as_of_date`, `input_cutoff_ts`, `algo_version_set_json`, `is_replay`), `strength_anchor_states` (`anchor_series_epoch`), `energy_balance_states` (полная матрица $P_t$ + `forecast_w_14d/28d`), `recovery_channel_states`, `athlete_operational_modes`, `recommendations_audit` (`CHECK (causal_lint_passed = true)`), `decision_verifications`.

**Гарантия воспроизводимости:** все чтения строго ограничены `obs_date <= as_of_date AND recorded_at <= input_cutoff_ts`; инъекция `Clock`; пересчёт `Replay` пишет в `calculation_runs` с `is_replay = true`, не меняя продакшн-аудит.

---

## 4. Аналитический пайплайн (8 этапов)
`1. Сбор` $\to$ `2. Валидация (Pydantic + >4 MAD карантин)` $\to$ `3. Препроцессинг (сетка без интерполяции, W_eff, V_mw, e1RM±σ)` $\to$ `4. Хранение (ACID, идемпотентность)` $\to$ `5. Анализ (4 изолированных движка)` $\to$ `6. Принятие решения (D9 Вето → Фазы 0–3 → D1–D10)` $\to$ `7. Рекомендация (Уверенность + 3 части + causal_lint + Аудит)` $\to$ `8. Оценка результата (отложенная верификация через 1–4 нед.)`.

---

## 5. Технологический стек, безопасность и стратегия тестирования
* **Стек:** Python 3.12+, NumPy, SciPy, pandas, `ruptures` (PELT), scikit-learn (`[v1.5+/v2]`), Pydantic v2, PostgreSQL 16, SQLAlchemy 2.x (async), Alembic, FastAPI, aiogram 3.x (PG FSM), pytest + Hypothesis, Docker Compose. Без Redis/Celery в MVP (`ADR-002`).
* **Безопасность:** минимизация ПДн (UUID), TLS 1.3, AEAD-шифрование `reds_screenings`, изоляция по `athlete_id`, авторизация через `Telegram WebApp initData` $\to$ JWT, секреты вне git, ежедневные зашифрованные бэкапы + WAL, полный экспорт (JSON/CSV) и каскадный `hard delete`.
* **Тестирование (6 уровней):** (1) Unit + Hypothesis на инварианты; (2) Интеграция с PostgreSQL + тест нулевой утечки будущего; (3) Монте-Карло ($\ge 1\,000$ профилей — **Шлюз 6A**); (4) 25 Golden Edge-Cases `SC-01`–`SC-25` (**Шлюз 6A**); (5) Expanding-window backtesting (**Шлюз 8B**); (6) Автоматическая матрица `@pytest.mark.req(...)`.

---

## 6. Технические риски (`TR-01`–`TR-07`)
* **TR-01:** Расходимость $P_t$ в Калмане $\to$ форма Джозефа + верхний лимит дисперсии + Hypothesis.
* **TR-02:** Lookahead bias в бэктестинге $\to$ `as_of_date`/`input_cutoff_ts` + интеграционный тест `T+1`.
* **TR-03:** Высокое трение парсера Telegram $\to$ детерминированный парсер + кнопка повтора прошлой сессии.
* **TR-04:** Ошибки часовых поясов $\to$ привязка к локальной `obs_date` по `athletes.timezone`.
* **TR-05:** Утечка чувствительных данных $\to$ AEAD-шифрование, запрет логирования ПДн, скан секретов.
* **TR-06:** Фрагментация API трекеров (`[v1.5+]`) $\to$ изоляция за `ExternalImportAdapterPort` и эпохи.
* **TR-07:** Нестабильность эвристических порогов $\to$ хранение строго в `algorithm_versions.params_json`.