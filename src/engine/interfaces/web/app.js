/* Production Telegram Mini App client (T-08.6, DEC-09) */
(() => {
  'use strict';

  const state = {
    jwt: null,
    dashboard: null,
    rir: 2,
    setsCount: 1,
    selectedAnchorCode: null,
    checkin: { sleep_quality: 3, fatigue: 4, stress: 4, joint_pain: 1 },
    reminderEnabled: false,
    program: null,
    programDraft: null,
    editingProgram: false,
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
      history: 'профиль и справка',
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
    const pts = (anchor.points && anchor.points.length)
      ? anchor.points
      : [{ date: '', e1rm_kg: anchor.e1rm_kg, sigma_kg: anchor.sigma_kg || 2.5 }];
    const topVals = pts.map((p) => p.e1rm_kg + (p.sigma_kg || 2.5));
    const botVals = pts.map((p) => p.e1rm_kg - (p.sigma_kg || 2.5));
    const yMax = Math.ceil((Math.max(...topVals) + 3) / 2) * 2;
    const yMin = Math.floor((Math.min(...botVals) - 3) / 2) * 2;
    const topPx = 20;
    const botPx = 144;
    const yMid = (topPx + botPx) / 2;
    const leftX = 24;
    const rightX = 300;

    const coords = pts.map((p, i) => {
      const x = pts.length > 1 ? leftX + (i / (pts.length - 1)) * (rightX - leftX) : rightX;
      const y = mapY(p.e1rm_kg, yMin, yMax, topPx, botPx);
      const yTop = mapY(p.e1rm_kg + (p.sigma_kg || 2.5), yMin, yMax, topPx, botPx);
      const yBot = mapY(p.e1rm_kg - (p.sigma_kg || 2.5), yMin, yMax, topPx, botPx);
      return { x, y, yTop, yBot, val: p.e1rm_kg, date: p.date };
    });

    let bandHtml = '';
    let lineHtml = '';
    if (coords.length === 1) {
      const c = coords[0];
      bandHtml = `<rect x="${leftX}" y="${c.yTop.toFixed(1)}" width="${rightX - leftX}" height="${Math.max(4, c.yBot - c.yTop).toFixed(1)}" fill="var(--ci-fill)" />`;
      lineHtml = `<line x1="${leftX}" y1="${c.y.toFixed(1)}" x2="${rightX}" y2="${c.y.toFixed(1)}" stroke="var(--accent)" stroke-width="2.2" stroke-dasharray="4 3" />`;
    } else {
      const upper = coords.map((c) => `${c.x.toFixed(1)},${c.yTop.toFixed(1)}`).join(' ');
      const lower = coords.slice().reverse().map((c) => `${c.x.toFixed(1)},${c.yBot.toFixed(1)}`).join(' ');
      bandHtml = `<polygon points="${upper} ${lower}" fill="var(--ci-fill)" />`;
      lineHtml = `<polyline points="${coords.map((c) => `${c.x.toFixed(1)},${c.y.toFixed(1)}`).join(' ')}" fill="none" stroke="var(--accent)" stroke-width="2.4" />`;
    }
    const dotsHtml = coords.map((c) => `<circle cx="${c.x.toFixed(1)}" cy="${c.y.toFixed(1)}" r="3.5" fill="var(--accent)" />`).join('');
    const last = coords[coords.length - 1];
    const firstDate = pts[0].date ? pts[0].date.slice(5) : '';
    const lastDate = pts[pts.length - 1].date ? pts[pts.length - 1].date.slice(5) : '';

    svg.innerHTML = `
      <line x1="0" y1="${topPx}" x2="358" y2="${topPx}" stroke="var(--grid-line)" stroke-width="1" />
      <line x1="0" y1="${yMid.toFixed(1)}" x2="358" y2="${yMid.toFixed(1)}" stroke="var(--grid-line)" stroke-width="1" />
      <line x1="0" y1="${botPx}" x2="358" y2="${botPx}" stroke="var(--border)" stroke-width="1" />
      ${bandHtml}
      ${lineHtml}
      ${dotsHtml}
      <text x="308" y="${(last.y + 4).toFixed(1)}" fill="var(--text)" font-family="IBM Plex Mono, monospace" font-size="12" font-weight="500">${last.val.toFixed(1)}</text>
      <text x="0" y="15" fill="var(--muted)" font-family="IBM Plex Mono, monospace" font-size="10">${yMax} кг</text>
      <text x="0" y="140" fill="var(--muted)" font-family="IBM Plex Mono, monospace" font-size="10">${yMin} кг</text>
      ${firstDate ? `<text x="${leftX}" y="160" fill="var(--muted)" font-family="IBM Plex Mono, monospace" font-size="10">${firstDate}</text>` : ''}
      ${lastDate && lastDate !== firstDate ? `<text x="${rightX}" y="160" text-anchor="end" fill="var(--muted)" font-family="IBM Plex Mono, monospace" font-size="10">${lastDate}</text>` : ''}
    `;
  }

  function renderSelectedAnchor(anchors) {
    const sel = document.getElementById('anchor-chart-select');
    const validAnchors = (anchors || []).filter((a) => a.e1rm_kg != null);
    if (!validAnchors.length) {
      if (sel) sel.classList.add('hidden');
      document.getElementById('chart-strength-title').textContent = 'якорное упражнение · расчётный 1RM';
      document.getElementById('live-e1rm').innerHTML = '<span class="num">—</span><span class="hero-unit">кг</span>';
      document.getElementById('chart-strength-slope').textContent = '○ мало данных';
      renderStrengthChart(null);
      return;
    }
    if (!state.selectedAnchorCode || !validAnchors.some((a) => a.exercise_code === state.selectedAnchorCode)) {
      state.selectedAnchorCode = validAnchors[0].exercise_code;
    }
    if (sel) {
      sel.classList.toggle('hidden', validAnchors.length < 2);
      sel.innerHTML = validAnchors
        .map((a) => `<option value="${a.exercise_code}"${a.exercise_code === state.selectedAnchorCode ? ' selected' : ''}>${a.exercise_name}</option>`)
        .join('');
    }
    const anchor = validAnchors.find((a) => a.exercise_code === state.selectedAnchorCode) || validAnchors[0];
    document.getElementById('chart-strength-title').textContent = `${anchor.exercise_name} · расчётный 1RM`;
    document.getElementById('live-e1rm').innerHTML = `<span class="num">${anchor.e1rm_kg.toFixed(1)} ± ${(anchor.sigma_kg || 0).toFixed(1)}</span><span class="hero-unit">кг</span>`;
    const sl = anchor.slope_pct_per_week;
    document.getElementById('chart-strength-slope').innerHTML = sl != null ? `● <span class="num">${sl > 0 ? '+' : ''}${sl.toFixed(1)}%</span>/нед` : '○ мало данных';
    renderStrengthChart(anchor);
  }

  function prefillFromExercise(code, plannedSets, plannedReps, plannedRir) {
    const lastMap = (state.dashboard && state.dashboard.workout && state.dashboard.workout.last_by_exercise) || {};
    const last = lastMap[code];
    const wEl = document.getElementById('inp-weight');
    const rEl = document.getElementById('inp-reps');
    if (last) {
      if (wEl && last.weight_kg != null) wEl.value = last.weight_kg;
      if (rEl && last.reps != null) rEl.value = last.reps;
    } else if (plannedReps) {
      const m = String(plannedReps).match(/\d+/);
      if (m && rEl) rEl.value = parseInt(m[0], 10);
    }
    if (plannedSets != null) {
      const sc = Math.min(4, Math.max(1, parseInt(plannedSets, 10) || 1));
      state.setsCount = sc;
      document.querySelectorAll('#sets-count-group .seg-btn').forEach((b) => {
        b.classList.toggle('active', parseInt(b.dataset.val, 10) === sc);
      });
    }
    const targetRir = plannedRir != null ? plannedRir : (last && last.rir != null ? last.rir : null);
    if (targetRir != null) {
      const rirNum = Math.min(4, Math.max(0, Math.round(parseFloat(targetRir))));
      state.rir = rirNum;
      document.querySelectorAll('#rir-group .seg-btn').forEach((b) => {
        b.classList.toggle('active', parseFloat(b.dataset.val) === rirNum);
      });
    }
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
    renderSelectedAnchor(dash.workout.anchors || []);

    state.program = dash.workout.program || null;
    if (!state.editingProgram) {
      renderProgramView(state.program);
    }

    document.getElementById('sets-tbody').innerHTML = (dash.workout.today_sets || []).length
      ? (dash.workout.today_sets || [])
          .map((row) => `<tr><td>${row.exercise_name}</td><td class="r num">${row.weight_kg.toFixed(1)} × ${row.reps}</td><td class="r num">${row.rir != null ? row.rir : '—'}</td><td class="r"><button type="button" class="theme-btn" data-del-set="${row.set_id}" title="удалить">×</button></td></tr>`)
          .join('')
      : '<tr><td colspan="4" class="sec-note">сегодня подходов ещё не записано</td></tr>';

    document.getElementById('volume-tbody').innerHTML = (dash.workout.weekly_volume || [])
      .map((row) => `<tr><td>${row.muscle}</td><td class="r num">${row.sets.toFixed(1)}</td></tr>`)
      .join('');

    // Independent recovery channels
    document.getElementById('recovery-tbody').innerHTML = (dash.recovery.channels || [])
      .map((ch) => `<tr><td>${ch.channel}</td><td class="r num">${ch.today != null ? ch.today : '—'}</td><td class="r num">${ch.mean_7d != null ? ch.mean_7d : '—'}</td><td class="r st-${ch.status_tone}">${ch.status_label}</td></tr>`)
      .join('');

    // Check-in reminder settings
    if (dash.recovery && dash.recovery.reminder) {
      const rem = dash.recovery.reminder;
      state.reminderEnabled = Boolean(rem.enabled);
      document.querySelectorAll('#rem-enabled-group .seg-btn').forEach((b) => {
        b.classList.toggle('active', (b.dataset.val === '1') === state.reminderEnabled);
      });
      const tEl = document.getElementById('rem-time');
      if (tEl && rem.reminder_time) tEl.value = rem.reminder_time;
      const tzEl = document.getElementById('rem-tz');
      if (tzEl && rem.timezone) tzEl.value = rem.timezone;
      const noteEl = document.getElementById('rem-status-note');
      if (noteEl) {
        noteEl.textContent = state.reminderEnabled ? `каждый день в ${rem.reminder_time}` : 'выключено';
      }
    }

    // Profile & direction controls
    if (dash.profile) {
      const goalNames = {
        hypertrophy: 'гипертрофия',
        strength: 'сила',
        powerbuilding: 'пауэрбилдинг',
        streetlifting: 'стритлифтинг',
      };
      const goalEl = document.getElementById('workout-goal-label');
      if (goalEl) {
        goalEl.textContent = `${goalNames[dash.profile.training_goal] || dash.profile.training_goal} · ${dash.profile.weekly_frequency} дн/нед`;
      }
      const setVal = (id, val) => {
        const el = document.getElementById(id);
        if (el && val != null) el.value = String(val);
      };
      setVal('prof-tgoal', dash.profile.training_goal);
      setVal('prof-freq', dash.profile.weekly_frequency);
      setVal('prof-ngoal', dash.profile.nutrition_goal);
      setVal('prof-nmode', dash.profile.nutrition_mode);
    }

    // Verification history
    const histHost = document.getElementById('history-container');
    histHost.innerHTML = (dash.history || []).length
      ? dash.history
          .map((h) => `<details><summary><span class="num">${h.verified_on}</span> · ${h.status_label}</summary><div class="details-body"><p class="notice-p">${h.notes || 'проверка выполнена по плану'}</p></div></details>`)
          .join('')
      : '<p class="sec-note">пока нет завершённых проверок решений.</p>';
  }

  function renderProgramView(prog) {
    const view = document.getElementById('program-view');
    const editor = document.getElementById('program-editor');
    const sub = document.getElementById('program-subtitle');
    const editBtn = document.getElementById('btn-edit-program');
    editor.classList.add('hidden');
    view.classList.remove('hidden');
    if (!prog || !prog.days || prog.days.length === 0) {
      sub.textContent = 'не создана';
      editBtn.classList.add('hidden');
      view.innerHTML = '<p class="sec-note">нажмите «сгенерировать программу», чтобы собрать план по вашему профилю.</p>';
      return;
    }
    sub.textContent = prog.title || 'активный план';
    editBtn.classList.remove('hidden');
    view.innerHTML = prog.days
      .map((day, idx) => {
        const rows = (day.exercises || [])
          .map((ex) => `<tr class="prog-click-row" data-pick-ex="${ex.exercise_code}" data-pick-sets="${ex.sets}" data-pick-reps="${ex.reps}" data-pick-rir="${ex.rir}"><td>${ex.exercise_name}</td><td class="r num">${ex.sets} × ${ex.reps}</td><td class="r num">${ex.rir}</td></tr>`)
          .join('');
        return `<details${idx === 0 ? ' open' : ''}>
          <summary>${day.title}</summary>
          <div class="details-body">
            <table>
              <thead><tr><th>упражнение (нажмите для выбора)</th><th class="r">подх × повт</th><th class="r">RIR</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
        </details>`;
      })
      .join('');
  }

  function readDraftFromEditor() {
    const editor = document.getElementById('program-editor');
    const titleEl = editor.querySelector('#prog-title-input');
    if (!titleEl || !state.programDraft) return;
    state.programDraft.title = titleEl.value.trim() || 'моя программа тренировок';
    const dayBlocks = editor.querySelectorAll('[data-day-idx]');
    const nextDays = [];
    dayBlocks.forEach((block, dIdx) => {
      const dTitle = block.querySelector('[data-day-title]').value.trim() || `день ${dIdx + 1}`;
      const exRows = block.querySelectorAll('[data-ex-idx]');
      const exList = [];
      exRows.forEach((row) => {
        const sel = row.querySelector('[data-ex-code]');
        const opt = sel.options[sel.selectedIndex];
        exList.push({
          exercise_code: sel.value,
          exercise_name: opt ? opt.textContent : sel.value,
          sets: parseInt(row.querySelector('[data-ex-sets]').value, 10) || 3,
          reps: row.querySelector('[data-ex-reps]').value.trim() || '8-10',
          rir: parseFloat(row.querySelector('[data-ex-rir]').value),
        });
      });
      nextDays.push({ day_index: dIdx + 1, title: dTitle, exercises: exList });
    });
    state.programDraft.days = nextDays;
  }

  function renderProgramEditor() {
    const view = document.getElementById('program-view');
    const editor = document.getElementById('program-editor');
    const catalog = (state.dashboard && state.dashboard.workout && state.dashboard.workout.exercises) || [];
    const draft = state.programDraft;
    if (!draft) return;
    view.classList.add('hidden');
    editor.classList.remove('hidden');

    const optionsHtml = (selectedCode) => catalog
      .map((e) => `<option value="${e.code}"${e.code === selectedCode ? ' selected' : ''}>${e.name}</option>`)
      .join('');

    const daysHtml = (draft.days || []).map((day, dIdx) => {
      const exHtml = (day.exercises || []).map((ex, eIdx) => `
        <div class="prog-ex-row" data-ex-idx="${eIdx}">
          <select class="text-input" data-ex-code>${optionsHtml(ex.exercise_code)}</select>
          <input class="text-input num" data-ex-sets type="number" min="1" max="12" value="${ex.sets}" title="подходы" />
          <input class="text-input num" data-ex-reps type="text" value="${ex.reps}" title="повторы" />
          <input class="text-input num" data-ex-rir type="number" step="0.5" min="0" max="6" value="${Number.isFinite(ex.rir) ? ex.rir : 2}" title="RIR" />
          <button type="button" class="btn btn-sm" data-prog-act="del-ex" data-d="${dIdx}" data-e="${eIdx}">×</button>
        </div>`).join('');
      return `<div class="prog-day-edit" data-day-idx="${dIdx}">
        <div class="prog-day-head">
          <input class="text-input" data-day-title type="text" value="${day.title}" />
          <button type="button" class="btn btn-sm" data-prog-act="del-day" data-d="${dIdx}">×</button>
        </div>
        <div class="prog-ex-row" style="margin-bottom:2px;">
          <span class="field-label">упражнение</span><span class="field-label">подх</span><span class="field-label">повт</span><span class="field-label">RIR</span><span></span>
        </div>
        ${exHtml}
        <button type="button" class="btn btn-sm" data-prog-act="add-ex" data-d="${dIdx}">+ упражнение</button>
      </div>`;
    }).join('');

    editor.innerHTML = `
      <label class="field-label" for="prog-title-input">название программы</label>
      <input id="prog-title-input" class="text-input" type="text" value="${draft.title || ''}" />
      ${daysHtml}
      <div class="btn-row" style="margin-top: 10px;">
        <button type="button" class="btn btn-sm" data-prog-act="add-day">+ день</button>
      </div>
      <div class="btn-row">
        <button type="button" class="btn btn-primary" data-prog-act="save">сохранить программу</button>
        <button type="button" class="btn" data-prog-act="cancel">отмена</button>
      </div>
    `;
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

    ['sets-count-group', 'rir-group', 'chk-sleep', 'chk-fatigue', 'chk-stress', 'chk-pain', 'rem-enabled-group'].forEach((groupId) => {
      document.querySelectorAll(`#${groupId} .seg-btn`).forEach((btn) => {
        btn.addEventListener('click', () => {
          document.querySelectorAll(`#${groupId} .seg-btn`).forEach((b) => b.classList.remove('active'));
          btn.classList.add('active');
          const v = parseFloat(btn.dataset.val);
          if (groupId === 'sets-count-group') state.setsCount = parseInt(btn.dataset.val, 10) || 1;
          if (groupId === 'rir-group') state.rir = v;
          if (groupId === 'chk-sleep') state.checkin.sleep_quality = v;
          if (groupId === 'chk-fatigue') state.checkin.fatigue = v;
          if (groupId === 'chk-stress') state.checkin.stress = v;
          if (groupId === 'chk-pain') state.checkin.joint_pain = v;
          if (groupId === 'rem-enabled-group') state.reminderEnabled = btn.dataset.val === '1';
        });
      });
    });

    document.getElementById('ex-select').addEventListener('change', (ev) => {
      prefillFromExercise(ev.target.value);
    });

    const anchorSel = document.getElementById('anchor-chart-select');
    if (anchorSel) {
      anchorSel.addEventListener('change', (ev) => {
        state.selectedAnchorCode = ev.target.value;
        if (state.dashboard && state.dashboard.workout) {
          renderSelectedAnchor(state.dashboard.workout.anchors || []);
        }
      });
    }

    document.getElementById('btn-log-set').addEventListener('click', async () => {
      try {
        const exCode = document.getElementById('ex-select').value;
        const res = await apiFetch('/api/v1/workouts/sets', {
          method: 'POST',
          body: JSON.stringify({
            exercise: exCode,
            weight_kg: parseFloat(document.getElementById('inp-weight').value),
            reps: parseInt(document.getElementById('inp-reps').value, 10),
            rir: state.rir,
            sets_count: state.setsCount,
          }),
        });
        state.selectedAnchorCode = exCode;
        const cnt = res.sets_logged || state.setsCount || 1;
        const prefix = cnt > 1 ? `записано подходов: ${cnt}` : 'подход записан';
        showToast(res.e1rm.in_range ? `${prefix} · e1RM ${res.e1rm.mean_kg} ± ${res.e1rm.sigma_kg} кг` : prefix);
        await refreshDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('sets-tbody').addEventListener('click', async (ev) => {
      const btn = ev.target.closest('[data-del-set]');
      if (!btn) return;
      try {
        await apiFetch(`/api/v1/workouts/sets/${btn.dataset.delSet}`, { method: 'DELETE' });
        showToast('подход удалён');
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

    document.getElementById('btn-generate-program').addEventListener('click', async () => {
      try {
        const res = await apiFetch('/api/v1/program/generate', { method: 'POST' });
        state.program = res.program;
        state.editingProgram = false;
        renderProgramView(state.program);
        showToast('программа тренировок сгенерирована');
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('btn-edit-program').addEventListener('click', () => {
      if (!state.program) return;
      state.programDraft = JSON.parse(JSON.stringify(state.program));
      state.editingProgram = true;
      renderProgramEditor();
    });

    document.getElementById('program-view').addEventListener('click', (ev) => {
      const row = ev.target.closest('[data-pick-ex]');
      if (!row) return;
      const code = row.dataset.pickEx;
      const exSelect = document.getElementById('ex-select');
      if (exSelect) {
        exSelect.value = code;
        const opt = exSelect.options[exSelect.selectedIndex];
        showToast(`выбрано: ${opt ? opt.textContent : code}`);
      }
      prefillFromExercise(code, row.dataset.pickSets, row.dataset.pickReps, row.dataset.pickRir);
      const form = document.getElementById('workout-log-form');
      if (form) form.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    });

    document.getElementById('program-editor').addEventListener('click', async (ev) => {
      const btn = ev.target.closest('[data-prog-act]');
      if (!btn || !state.programDraft) return;
      const act = btn.dataset.progAct;
      const dIdx = parseInt(btn.dataset.d, 10);
      const eIdx = parseInt(btn.dataset.e, 10);
      const catalog = (state.dashboard && state.dashboard.workout && state.dashboard.workout.exercises) || [];

      if (act === 'cancel') {
        state.editingProgram = false;
        state.programDraft = null;
        renderProgramView(state.program);
        return;
      }
      readDraftFromEditor();
      if (act === 'add-ex' && state.programDraft.days[dIdx]) {
        const firstEx = catalog[0] || { code: 'barbell_bench_press', name: 'жим штанги лёжа' };
        state.programDraft.days[dIdx].exercises.push({
          exercise_code: firstEx.code,
          exercise_name: firstEx.name,
          sets: 3,
          reps: '8-10',
          rir: 2,
        });
        renderProgramEditor();
      } else if (act === 'del-ex' && state.programDraft.days[dIdx]) {
        if (state.programDraft.days[dIdx].exercises.length <= 1) {
          showToast('в дне должно остаться хотя бы одно упражнение');
          return;
        }
        state.programDraft.days[dIdx].exercises.splice(eIdx, 1);
        renderProgramEditor();
      } else if (act === 'add-day') {
        if (state.programDraft.days.length >= 7) {
          showToast('максимум 7 тренировочных дней');
          return;
        }
        const firstEx = catalog[0] || { code: 'barbell_bench_press', name: 'жим штанги лёжа' };
        state.programDraft.days.push({
          day_index: state.programDraft.days.length + 1,
          title: `день ${state.programDraft.days.length + 1}`,
          exercises: [{ exercise_code: firstEx.code, exercise_name: firstEx.name, sets: 3, reps: '8-10', rir: 2 }],
        });
        renderProgramEditor();
      } else if (act === 'del-day') {
        if (state.programDraft.days.length <= 1) {
          showToast('в программе должен остаться хотя бы один день');
          return;
        }
        state.programDraft.days.splice(dIdx, 1);
        renderProgramEditor();
      } else if (act === 'save') {
        try {
          const res = await apiFetch('/api/v1/program', {
            method: 'PUT',
            body: JSON.stringify(state.programDraft),
          });
          state.program = res.program;
          state.editingProgram = false;
          state.programDraft = null;
          renderProgramView(state.program);
          showToast('программа тренировок сохранена');
        } catch (err) {
          showToast(err.message);
        }
      }
    });

    document.getElementById('btn-save-checkin').addEventListener('click', async () => {
      try {
        const payload = Object.assign({}, state.checkin);
        const shEl = document.getElementById('chk-sleep-hours');
        if (shEl && shEl.value !== '') {
          payload.sleep_hours = parseFloat(shEl.value);
        }
        await apiFetch('/api/v1/recovery/checkin', { method: 'POST', body: JSON.stringify(payload) });
        showToast('чек-ин восстановления сохранён');
        await refreshDashboard();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById('btn-save-reminder').addEventListener('click', async () => {
      try {
        const res = await apiFetch('/api/v1/recovery/reminder', {
          method: 'PUT',
          body: JSON.stringify({
            enabled: state.reminderEnabled,
            reminder_time: document.getElementById('rem-time').value || '08:30',
            timezone: document.getElementById('rem-tz').value || 'Europe/Moscow',
          }),
        });
        showToast(res.enabled ? `напоминание включено на ${res.reminder_time}` : 'напоминание выключено');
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

    document.getElementById('btn-save-profile').addEventListener('click', async () => {
      try {
        await apiFetch('/api/v1/profile', {
          method: 'PATCH',
          body: JSON.stringify({
            training_goal: document.getElementById('prof-tgoal').value,
            weekly_frequency: parseInt(document.getElementById('prof-freq').value, 10),
            nutrition_goal: document.getElementById('prof-ngoal').value,
            nutrition_mode: document.getElementById('prof-nmode').value,
          }),
        });
        showToast('настройки сохранены · можно перегенерировать программу');
        await refreshDashboard();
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
