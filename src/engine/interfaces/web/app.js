/* Production Telegram Mini App client (T-08.6, DEC-09) */
(() => {
  'use strict';

  const state = {
    jwt: null,
    dashboard: null,
    rir: 2,
    checkin: { sleep_quality: 3, fatigue: 4, stress: 4, joint_pain: 1 },
  };

  function showToast(msg) {
    const el = document.getElementById('toast');
    el.textContent = msg;
    el.classList.remove('hidden');
    window.clearTimeout(showToast._t);
    showToast._t = window.setTimeout(() => el.classList.add('hidden'), 2600);
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    document.getElementById('btn-theme').textContent = theme === 'dark' ? 'светлая' : 'тёмная';
  }

  function openTab(tab) {
    document.querySelectorAll('.screen').forEach((s) => s.classList.remove('active'));
    document.getElementById('screen-' + tab).classList.add('active');
    document.querySelectorAll('.nav-btn').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    const labels = {
      today: 'сегодня',
      workout: 'тренировка',
      nutrition: 'питание и вес',
      recovery: 'восстановление',
      history: 'история и данные',
    };
    document.getElementById('header-title').textContent = labels[tab] || 'сегодня';
  }

  async function apiFetch(path, options = {}) {
    const headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
    if (state.jwt) headers.Authorization = `Bearer ${state.jwt}`;
    const res = await fetch(path, Object.assign({}, options, { headers }));
    if (!res.ok) {
      let detail = 'ошибка запроса';
      try {
        const body = await res.json();
        detail = body.detail || detail;
      } catch (_) {}
      throw new Error(detail);
    }
    const ctype = res.headers.get('content-type') || '';
    return ctype.includes('application/json') ? res.json() : res;
  }

  /* Точное линейное масштабирование оси Y для SVG-графиков */
  function mapY(val, yMin, yMax, topPx, bottomPx) {
    if (yMax <= yMin) return (topPx + bottomPx) / 2;
    const ratio = (yMax - val) / (yMax - yMin);
    return topPx + ratio * (bottomPx - topPx);
  }

  function renderWeightChart(svgId, points, forecast, heightPx) {
    const svg = document.getElementById(svgId);
    if (!svg || !forecast) return;
    const vals = points.map((p) => p.weight_kg).concat([forecast.today_kg, forecast.d14_kg, forecast.d28_kg]);
    const minV = Math.floor((Math.min(...vals) - 0.5) * 2) / 2;
    const maxV = Math.ceil((Math.max(...vals) + 0.5) * 2) / 2;
    const topPx = heightPx > 120 ? 22 : 16;
    const bottomPx = heightPx > 120 ? 148 : 76;
    const midY = (topPx + bottomPx) / 2;
    const todayX = 224;

    const yToday = mapY(forecast.today_kg, minV, maxV, topPx, bottomPx);
    const y14 = mapY(forecast.d14_kg, minV, maxV, topPx, bottomPx);
    const y28 = mapY(forecast.d28_kg, minV, maxV, topPx, bottomPx);

    const histCircles = points
      .map((pt, i) => {
        const x = points.length > 1 ? 16 + (i / (points.length - 1)) * (todayX - 16) : todayX;
        const y = mapY(pt.weight_kg, minV, maxV, topPx, bottomPx);
        return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="2.8" fill="var(--muted)" />`;
      })
      .join('');

    const histLinePts = points
      .map((pt, i) => {
        const x = points.length > 1 ? 16 + (i / (points.length - 1)) * (todayX - 16) : todayX;
        const y = mapY(pt.weight_kg, minV, maxV, topPx, bottomPx);
        return `${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(' ');

    const ciTop28 = mapY(forecast.d28_kg + 0.35, minV, maxV, topPx, bottomPx);
    const ciBot28 = mapY(forecast.d28_kg - 0.35, minV, maxV, topPx, bottomPx);

    svg.innerHTML = `
      <line x1="0" y1="${topPx}" x2="358" y2="${topPx}" stroke="var(--grid-line)" stroke-width="1" />
      <line x1="0" y1="${midY.toFixed(1)}" x2="358" y2="${midY.toFixed(1)}" stroke="var(--grid-line)" stroke-width="1" />
      <line x1="0" y1="${bottomPx}" x2="358" y2="${bottomPx}" stroke="var(--border)" stroke-width="1" />
      <line x1="${todayX}" y1="${topPx}" x2="${todayX}" y2="${bottomPx}" stroke="var(--border)" stroke-width="1" stroke-dasharray="2 2" />
      <polygon points="${todayX},${(yToday - 4).toFixed(1)} 272,${(y14 - 8).toFixed(1)} 320,${ciTop28.toFixed(1)} 320,${ciBot28.toFixed(1)} 272,${(y14 + 8).toFixed(1)} ${todayX},${(yToday + 4).toFixed(1)}" fill="var(--ci-fill)" />
      ${histLinePts ? `<polyline points="${histLinePts}" fill="none" stroke="var(--text)" stroke-width="2.2" />` : ''}
      <polyline points="${todayX},${yToday.toFixed(1)} 272,${y14.toFixed(1)} 320,${y28.toFixed(1)}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-dasharray="4 3" />
      ${histCircles}
      <circle cx="${todayX}" cy="${yToday.toFixed(1)}" r="3.6" fill="var(--text)" />
      <text x="0" y="${topPx - 4}" fill="var(--muted)" font-family="IBM Plex Mono, monospace" font-size="10">${maxV.toFixed(1)} кг</text>
      <text x="0" y="${bottomPx - 4}" fill="var(--muted)" font-family="IBM Plex Mono, monospace" font-size="10">${minV.toFixed(1)} кг</text>
      <text x="326" y="${(y28 + 4).toFixed(1)}" fill="var(--accent)" font-family="IBM Plex Mono, monospace" font-size="11" font-weight="500">${forecast.d28_kg.toFixed(1)}</text>
    `;
  }

  function renderStrengthChart(anchor) {
    const svg = document.getElementById('svg-strength');
    if (!svg) return;
    if (!anchor || anchor.e1rm_kg == null) {
      svg.innerHTML = `<text x="179" y="88" fill="var(--muted)" font-size="12" text-anchor="middle">недостаточно рабочих подходов для графика e1RM</text>`;
      return;
    }
    const val = anchor.e1rm_kg;
    const sigma = anchor.sigma_kg || 2.5;
    const yMax = Math.ceil((val + sigma + 4) / 2) * 2;
    const yMin = Math.floor((val - sigma - 8) / 2) * 2;
    const yVal = mapY(val, yMin, yMax, 20, 146);
    const yTop = mapY(val + sigma, yMin, yMax, 20, 146);
    const yBot = mapY(val - sigma, yMin, yMax, 20, 146);
    const yMid = (20 + 146) / 2;

    svg.innerHTML = `
      <line x1="0" y1="20" x2="358" y2="20" stroke="var(--grid-line)" stroke-width="1" />
      <line x1="0" y1="${yMid}" x2="358" y2="${yMid}" stroke="var(--grid-line)" stroke-width="1" />
      <line x1="0" y1="146" x2="358" y2="146" stroke="var(--border)" stroke-width="1" />
      <rect x="24" y="${yTop.toFixed(1)}" width="276" height="${Math.max(4, yBot - yTop).toFixed(1)}" fill="var(--ci-fill)" />
      <line x1="24" y1="${yVal.toFixed(1)}" x2="300" y2="${yVal.toFixed(1)}" stroke="var(--accent)" stroke-width="2.5" />
      <circle cx="300" cy="${yVal.toFixed(1)}" r="4" fill="var(--accent)" />
      <text x="308" y="${(yVal + 4).toFixed(1)}" fill="var(--text)" font-family="IBM Plex Mono, monospace" font-size="12" font-weight="500">${val.toFixed(1)}</text>
      <text x="0" y="15" fill="var(--muted)" font-family="IBM Plex Mono, monospace" font-size="10">${yMax} кг</text>
      <text x="0" y="142" fill="var(--muted)" font-family="IBM Plex Mono, monospace" font-size="10">${yMin} кг</text>
    `;
  }

  function renderDashboard(dash) {
    state.dashboard = dash;
    const meta = document.getElementById('header-meta');
    meta.textContent = dash.safety_restricted ? '■ ограничение' : (dash.mode_label || 'обычный режим');
    meta.className = dash.safety_restricted ? 'app-meta st-alert' : 'app-meta';
    document.getElementById('safety-banner').classList.toggle('hidden', !dash.safety_restricted);

    if (!dash.has_profile) return;

    const s = dash.summary;
    const rateStr = `${s.weekly_rate_pct > 0 ? '+' : ''}${s.weekly_rate_pct.toFixed(1)}%`;
    document.getElementById('kpi-tdee').textContent = s.tdee_kcal;
    document.getElementById('kpi-tdee-sigma').textContent = s.tdee_sigma_kcal;
    document.getElementById('kpi-weight').textContent = s.weight_kg.toFixed(1);
    document.getElementById('kpi-rate').textContent = rateStr;
    document.getElementById('kpi-f28').textContent = s.forecast_28d_kg.toFixed(1);

    document.getElementById('nutr-tdee').textContent = s.tdee_kcal;
    document.getElementById('nutr-tdee-sigma').textContent = s.tdee_sigma_kcal;
    document.getElementById('nutr-f14').textContent = s.forecast_14d_kg.toFixed(1);
    document.getElementById('nutr-f28').textContent = s.forecast_28d_kg.toFixed(1);
    document.getElementById('nutr-rate').textContent = rateStr;
    document.getElementById('floor-kcal').textContent = s.calorie_floor_kcal;
    document.getElementById('floor-prot').textContent = s.protein_floor_g;
    document.getElementById('floor-fat').textContent = s.fat_floor_g != null ? s.fat_floor_g : 'не задан';

    renderWeightChart('svg-today-trend', dash.charts.bodyweight_points, dash.charts.forecast, 84);
    renderWeightChart('svg-weight-forecast', dash.charts.bodyweight_points, dash.charts.forecast, 180);

    // Proposals
    const propHost = document.getElementById('proposals-container');
    propHost.innerHTML = (dash.proposals || [])
      .map((p) => {
        const lockedCls = p.blocked_by_safety ? ' locked' : '';
        const kicker = p.blocked_by_safety
          ? '<div class="notice-kicker st-alert">■ заблокировано ограничением безопасности</div>'
          : `<div class="notice-kicker">${p.title} · ${p.confidence_label}</div>`;
        const disabledAttr = p.blocked_by_safety ? ' disabled' : '';
        const btns = p.requires_confirmation
          ? `<div class="btn-row">
               <button class="btn btn-primary" data-decide="accept" data-ref="${p.ref}"${disabledAttr}>применить</button>
               <button class="btn" data-decide="reject" data-ref="${p.ref}"${disabledAttr}>отклонить</button>
             </div>`
          : '';
        return `<div class="notice${lockedCls}">
          ${kicker}
          <p class="notice-headline">${p.action_text}</p>
          <details>
            <summary>обоснование и оговорка</summary>
            <div class="details-body">
              <p class="notice-p">${p.evidence_text}</p>
              <p class="notice-caveat">${p.caveat_text}</p>
            </div>
          </details>
          ${btns}
        </div>`;
      })
      .join('');

    // Exercises & strength
    const exSelect = document.getElementById('ex-select');
    if (exSelect.options.length === 0 && dash.workout.exercises) {
      exSelect.innerHTML = dash.workout.exercises
        .map((e) => `<option value="${e.code}">${e.name}${e.is_anchor ? ' (якорное)' : ''}</option>`)
        .join('');
    }
    const anchor = (dash.workout.anchors || [])[0] || null;
    if (anchor && anchor.e1rm_kg != null) {
      document.getElementById('chart-strength-title').textContent = `${anchor.exercise_name} · расчётный 1RM`;
      document.getElementById('live-e1rm').innerHTML = `<span class="num">${anchor.e1rm_kg.toFixed(1)} ± ${(anchor.sigma_kg || 0).toFixed(1)}</span><span class="hero-unit">кг</span>`;
      const sl = anchor.slope_pct_per_week;
      document.getElementById('chart-strength-slope').innerHTML = sl != null ? `● <span class="num">${sl > 0 ? '+' : ''}${sl.toFixed(1)}%</span>/нед` : '○ мало данных';
    }
    renderStrengthChart(anchor);

    document.getElementById('sets-tbody').innerHTML = (dash.workout.today_sets || [])
      .map((row) => `<tr><td>${row.exercise_name}</td><td class="r num">${row.weight_kg.toFixed(1)} × ${row.reps}</td><td class="r num">${row.rir != null ? row.rir : '—'}</td></tr>`)
      .join('');

    document.getElementById('volume-tbody').innerHTML = (dash.workout.weekly_volume || [])
      .map((row) => `<tr><td>${row.muscle}</td><td class="r num">${row.sets.toFixed(1)}</td></tr>`)
      .join('');

    // Independent recovery channels
    document.getElementById('recovery-tbody').innerHTML = (dash.recovery.channels || [])
      .map((ch) => `<tr><td>${ch.channel}</td><td class="r num">${ch.today != null ? ch.today : '—'}</td><td class="r num">${ch.mean_7d != null ? ch.mean_7d : '—'}</td><td class="r st-${ch.status_tone}">${ch.status_label}</td></tr>`)
      .join('');

    // Verification history
    const histHost = document.getElementById('history-container');
    histHost.innerHTML = (dash.history || []).length
      ? dash.history
          .map((h) => `<details><summary><span class="num">${h.verified_on}</span> · ${h.status_label}</summary><div class="details-body"><p class="notice-p">${h.notes || 'проверка выполнена по плану'}</p></div></details>`)
          .join('')
      : '<p class="sec-note">пока нет завершённых проверок решений.</p>';
  }

  async function refreshDashboard() {
    try {
      const dash = await apiFetch('/api/v1/dashboard');
      renderDashboard(dash);
    } catch (err) {
      showToast(err.message);
    }
  }

  function bindEvents() {
    document.querySelectorAll('.nav-btn').forEach((btn) => {
      btn.addEventListener('click', () => openTab(btn.dataset.tab));
    });
    document.querySelectorAll('[data-goto]').forEach((btn) => {
      btn.addEventListener('click', () => openTab(btn.dataset.goto));
    });
    document.getElementById('btn-theme').addEventListener('click', () => {
      const next = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
      applyTheme(next);
    });

    document.querySelectorAll('[data-step]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const el = document.getElementById(btn.dataset.step);
        const delta = parseFloat(btn.dataset.delta);
        const next = Math.max(0, Math.round(((parseFloat(el.value) || 0) + delta) * 10) / 10);
        el.value = next;
      });
    });

    ['rir-group', 'chk-sleep', 'chk-fatigue', 'chk-stress', 'chk-pain'].forEach((groupId) => {
      document.querySelectorAll(`#${groupId} .seg-btn`).forEach((btn) => {
        btn.addEventListener('click', () => {
          document.querySelectorAll(`#${groupId} .seg-btn`).forEach((b) => b.classList.remove('active'));
          btn.classList.add('active');
          const v = parseFloat(btn.dataset.val);
          if (groupId === 'rir-group') state.rir = v;
          if (groupId === 'chk-sleep') state.checkin.sleep_quality = v;
          if (groupId === 'chk-fatigue') state.checkin.fatigue = v;
          if (groupId === 'chk-stress') state.checkin.stress = v;
          if (groupId === 'chk-pain') state.checkin.joint_pain = v;
        });
      });
    });

    document.getElementById('btn-log-set').addEventListener('click', async () => {
      try {
        const res = await apiFetch('/api/v1/workouts/sets', {
          method: 'POST',
          body: JSON.stringify({
            exercise: document.getElementById('ex-select').value,
            weight_kg: parseFloat(document.getElementById('inp-weight').value),
            reps: parseInt(document.getElementById('inp-reps').value, 10),
            rir: state.rir,
          }),
        });
        showToast(res.e1rm.in_range ? `записано · e1RM ${res.e1rm.mean_kg} ± ${res.e1rm.sigma_kg} кг` : 'подход записан');
        await refreshDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('btn-repeat-session').addEventListener('click', async () => {
      try {
        const res = await apiFetch('/api/v1/workouts/repeat-last', { method: 'POST' });
        showToast(`повторено подходов: ${res.sets_copied}`);
        await refreshDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('btn-save-nutrition').addEventListener('click', async () => {
      const payload = {};
      const bw = document.getElementById('nutr-bw').value;
      const kcal = document.getElementById('nutr-kcal').value;
      const prot = document.getElementById('nutr-prot').value;
      const fat = document.getElementById('nutr-fat').value;
      const carb = document.getElementById('nutr-carb').value;
      if (bw) payload.weight_kg = parseFloat(bw);
      if (kcal && prot) {
        payload.calories_kcal = parseFloat(kcal);
        payload.protein_g = parseFloat(prot);
        if (fat) payload.fat_g = parseFloat(fat);
        if (carb) payload.carbs_g = parseFloat(carb);
      }
      try {
        await apiFetch('/api/v1/nutrition', { method: 'POST', body: JSON.stringify(payload) });
        showToast('данные питания и веса сохранены');
        await refreshDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('btn-save-checkin').addEventListener('click', async () => {
      try {
        await apiFetch('/api/v1/recovery/checkin', { method: 'POST', body: JSON.stringify(state.checkin) });
        showToast('чек-ин восстановления сохранён');
        await refreshDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('proposals-container').addEventListener('click', async (ev) => {
      const btn = ev.target.closest('[data-decide]');
      if (!btn || btn.disabled) return;
      try {
        const res = await apiFetch(`/api/v1/proposals/${btn.dataset.ref}/decide`, {
          method: 'POST',
          body: JSON.stringify({ accept: btn.dataset.decide === 'accept' }),
        });
        showToast(`рекомендация: ${res.status}`);
        await refreshDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('btn-export-json').addEventListener('click', async () => {
      try {
        const res = await apiFetch('/api/v1/privacy/export.json');
        const blob = new Blob([typeof res === 'string' ? res : JSON.stringify(res, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = 'athlete_export.json';
        a.click();
        URL.revokeObjectURL(url);
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('btn-export-csv').addEventListener('click', async () => {
      try {
        const res = await apiFetch('/api/v1/privacy/export.csv');
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = 'athlete_export_csv.zip';
        a.click();
        URL.revokeObjectURL(url);
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('btn-delete-account').addEventListener('click', async () => {
      if (!window.confirm('безвозвратно удалить профиль и все записи?')) return;
      try {
        await apiFetch('/api/v1/privacy/account', { method: 'DELETE' });
        showToast('профиль и все данные удалены');
      } catch (err) {
        showToast(err.message);
      }
    });
  }

  async function init() {
    bindEvents();
    const tg = window.Telegram && window.Telegram.WebApp;
    if (tg) {
      tg.ready();
      tg.expand();
      if (tg.colorScheme === 'light') applyTheme('light');
      if (tg.initData) {
        try {
          const auth = await apiFetch('/api/v1/auth/telegram', {
            method: 'POST',
            body: JSON.stringify({ init_data: tg.initData }),
          });
          state.jwt = auth.access_token;
          await refreshDashboard();
        } catch (err) {
          showToast(err.message);
        }
      } else {
        showToast('откройте приложение через кнопку меню «аналитика» или инлайн-кнопку бота');
      }
    }
  }

  document.addEventListener('DOMContentLoaded', init);
})();
