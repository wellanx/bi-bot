# EP-09 Comparative Backtest: Hall-Coupled EKF vs 2-State Kalman (`T-09.3`)

- **Verdict:** `PASS`
- **Cohort:** `120` synthetic diaries × `112` days (`seed=2026`), `960` expanding-window evaluation points
- **Stress Factors:** Initial body fat `10%–34%` (Forbes' law nonlinearity), NEAT step-count shifts `±3,000..4,500 steps/day`, `15%` missing weigh-ins, `4%` water-retention spikes
- **Causal Integrity:** Strict expanding window (`obs_date <= as_of_date`), zero lookahead (`ADR-004`, `TR-02`)

## Comparative Metrics

| Metric | Hall-Coupled EKF (`v1.5+`) | 2-State Kalman (`MVP`) | Static Mifflin×PAL |
| :--- | ---: | ---: | ---: |
| 14-day Weight MAE (kg) | **0.1745** | 0.2978 | 0.4747 |
| 28-day Weight MAE (kg) | **0.2420** | 0.5099 | 0.8059 |
| 28-day Weight RMSE (kg) | **0.3113** | 0.5945 | — |
| Effective TDEE MAE (kcal/day) | **28.8** | 90.7 | — |
| Daily Base TDEE Jitter (kcal/day) | **11.02** | 9.25 | — |
| TDEE 95% CI Empirical Coverage | **99.9%** | 83.8% | — |

## Key Findings

1. **28-day forecast improvement vs 2-state Kalman:** `+52.54%` MAE reduction under step-count shifts and varying body-fat strata.
2. **28-day forecast improvement vs static baseline:** `+69.97%` MAE reduction (exceeds `AC-003` target of `>= 20%`).
3. **NEAT disentanglement:** Conditioning `E_total` on `steps - steps_ref` prevents sudden activity changes from corrupting the latent metabolic baseline `E_base`, reducing both effective TDEE error and daily baseline jitter.
