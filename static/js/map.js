/* BrewMap — map.js */
'use strict';

// ── Состояние приложения ───────────────────────────────
let currentMode = 'business';
let currentH3   = null;
let map         = null;
let hexLayer    = null;
let allFeatures = [];   // полный массив GeoJSON из /api/heatmap
let filterMin   = 0;

// ── Инициализация карты ────────────────────────────────
function initMap() {
  map = L.map('map', {
    center: [43.115, 131.885],
    zoom: 12,
    zoomControl: true,
    attributionControl: true,
  });

  // Тёмные тайлы CartoDB Dark Matter
  L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
    attribution: '&copy; <a href="https://carto.com/attributions">CARTO</a> | OSM',
    subdomains: 'abcd',
    maxZoom: 19,
  }).addTo(map);

  map.zoomControl.setPosition('bottomright');
}

// ── Загрузка тепловой карты ────────────────────────────
async function loadHeatmap() {
  try {
    const res = await fetch('/api/heatmap');
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const geojson = await res.json();
    allFeatures = geojson.features || [];
    renderHexagons(allFeatures);
    hideLoading();
    loadStats();
  } catch (err) {
    console.error('Ошибка загрузки heatmap:', err);
    showToast('Ошибка загрузки данных', true);
    hideLoading();
  }
}

function renderHexagons(features) {
  if (hexLayer) map.removeLayer(hexLayer);

  // Показываем только материковые гексагоны с score >= filterMin
  const filtered = features.filter(f =>
    !f.properties.is_water && !f.properties.is_island && f.properties.score >= filterMin
  );

  hexLayer = L.geoJSON({ type: 'FeatureCollection', features: filtered }, {
    style:         styleHex,
    onEachFeature: bindHexEvents,
  }).addTo(map);
}

function styleHex(feature) {
  const { score, color, is_water } = feature.properties;

  if (is_water) {
    // Водные зоны: score=0, красный (#ff0000) — строительство невозможно
    return {
      fillColor:   color || '#ff0000',
      fillOpacity: 0.55,
      color:       'rgba(255,60,60,0.45)',
      weight:      1,
    };
  }

  // Обычные зоны: высокий score — ярче и с более заметной границей
  const isTop = score >= 80;
  return {
    fillColor:   color,
    fillOpacity: isTop ? 0.70 : 0.52,
    color:       isTop ? 'rgba(255,255,255,0.22)' : 'rgba(255,255,255,0.06)',
    weight:      isTop ? 1.2 : 0.7,
  };
}

function bindHexEvents(feature, layer) {
  const props = feature.properties;

  layer.on('mouseover', function() {
    if (props.is_water) {
      this.setStyle({ fillOpacity: 0.75, color: 'rgba(255,80,80,0.7)', weight: 1.5 });
      this.unbindTooltip();
      this.bindTooltip('🌊 Водная зона · score 0', {
        className: 'hex-hover-tooltip', sticky: true, direction: 'top',
      }).openTooltip();
      return;
    }

    this.setStyle({ fillOpacity: 0.88, color: 'rgba(255,255,255,0.38)', weight: 1.8 });
    this.bringToFront();

    this.unbindTooltip();
    const score = Math.round(props.score);
    this.bindTooltip(
      `<span style="color:${props.color};font-weight:700">${score}</span>`
      + ` / 100 &nbsp;·&nbsp; ${scoreLabel(score)}`,
      { className: 'hex-hover-tooltip', sticky: true, direction: 'top' }
    ).openTooltip();
  });

  layer.on('mouseout', function() {
    hexLayer.resetStyle(this);
    this.unbindTooltip();
  });

  layer.on('click', function() {
    openHexPanel(props.h3_index);
  });
}

function scoreLabel(score) {
  if (score >= 70) return '🟢 Высокий потенциал';
  if (score >= 45) return '🟡 Средний потенциал';
  return '🔴 Низкий потенциал';
}

// ── Статистика в шапке ─────────────────────────────────
async function loadStats() {
  try {
    const res = await fetch('/api/stats');
    if (!res.ok) return;
    const data = await res.json();
    document.getElementById('statHexagons').textContent      = data.total_hexagons;
    document.getElementById('statAvgScore').textContent      = data.avg_score;
    document.getElementById('statHighPotential').textContent = data.high_potential;
    updateRetrainBadge(data.next_retrain_in);
  } catch (err) {
    console.warn('Ошибка загрузки статистики:', err);
  }
}

function updateRetrainBadge(nextIn) {
  const el = document.getElementById('retrainBadge');
  if (!el) return;
  if (nextIn <= 0) {
    el.textContent = '⟳ Обновление модели...';
    el.className = 'retrain-badge active';
  } else {
    el.textContent = `${nextIn} оценок до обновления модели`;
    el.className = 'retrain-badge';
  }
}

// ── Детальная панель ───────────────────────────────────
async function openHexPanel(h3Index) {
  currentH3 = h3Index;

  let data;
  try {
    const res = await fetch(`/api/features/${h3Index}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    data = await res.json();
  } catch (err) {
    showToast('Ошибка получения данных', true);
    return;
  }

  const isWater = data.is_water;
  const s       = Math.round(data.score);

  // Анимация кольца score
  const circumference = 327;   // 2π × 52
  const ring = document.getElementById('ringFill');
  ring.style.stroke       = data.color;
  ring.style.filter       = isWater
    ? 'drop-shadow(0 0 8px rgba(255,60,60,0.5))'
    : `drop-shadow(0 0 8px ${data.color}66)`;
  ring.style.strokeDashoffset = circumference;
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      ring.style.strokeDashoffset = isWater
        ? circumference - (0 / 100) * circumference
        : circumference - (s / 100) * circumference;
    });
  });

  // Счётчик числа
  animateCounter(document.getElementById('popupScoreVal'), 0, s, 700);

  const actionsEl = document.getElementById('popupActions');

    if (isWater) {
      // Водная зона — специальный вид
      document.getElementById('popupTitle').textContent = 'Водная зона';
      document.getElementById('popupSubtitle').innerHTML =
        '<span class="score-badge water">Строительство невозможно</span>';
      document.getElementById('popupFactors').innerHTML = `
        <div class="water-notice">
          <span class="water-notice-icon">🌊</span>
          <p>Этот участок находится в акватории. Открыть кофейню здесь нельзя.</p>
        </div>
      `;
      // Скрываем все действия для воды
      if (actionsEl) actionsEl.style.display = 'none';
    } else {
      // Обычная зона
      document.getElementById('popupTitle').textContent = 'Оценка места';

      const badgeClass = s >= 70 ? 'high' : s >= 45 ? 'mid' : 'low';
      const badgeText  = s >= 70 ? 'Высокий' : s >= 45 ? 'Средний' : 'Низкий';
      document.getElementById('popupSubtitle').innerHTML =
        `<span class="score-badge ${badgeClass}">${badgeText} потенциал</span>`;

      renderFactors(data.factors);

      // Показываем кнопки голосования только в режиме rating
      if (actionsEl) actionsEl.style.display = currentMode === 'rating' ? 'block' : 'none';

      const voted = sessionStorage.getItem('voted_' + h3Index);
      ['voteYes', 'voteNo'].forEach(id => {
        const btn = document.getElementById(id);
        btn.disabled = !!voted;
        btn.classList.toggle('voted', !!voted);
      });

      updateSidebarSelection(s, data.color, data.factors);
    }

  // Открываем панель
  // Отключаем перетаскивание карты и масштабирование на мобильных, чтобы листать панель спокойно
  try {
    if (map) {
      map.dragging.disable();
      map.touchZoom.disable();
      map.doubleClickZoom.disable();
      map.scrollWheelZoom.disable();
      if (map.keyboard && map.keyboard.disable) map.keyboard.disable();
    }
  } catch(e) { console.warn('Map disable failed', e); }

  document.getElementById('popupPanel').classList.add('open');
  document.getElementById('popupBackdrop').classList.add('visible');
  document.body.classList.add('panel-open');   // для позиционирования toast
}

function renderFactors(f) {
  const factorsEl = document.getElementById('popupFactors');
  factorsEl.innerHTML = '';

  const defs = [
    { key: 'coffee_shops_count',    icon: '☕', name: 'Кофеен рядом',       max: 10, unit: 'шт', inverse: true },
    { key: 'residential_buildings', icon: '🏠', name: 'Жилых зданий',       max: 50, unit: 'шт' },
    { key: 'bus_stops_count',       icon: '🚌', name: 'Остановок',          max: 8,  unit: 'шт' },
    { key: 'atm_count',             icon: '💳', name: 'Банкоматов',         max: 8,  unit: 'шт' },
    { key: 'university_distance',   icon: '🎓', name: 'До ближайшего вуза', isDistance: true },
    { key: 'office_buildings',      icon: '🏢', name: 'Офисных зданий',     max: 20, unit: 'шт' },
  ];

  defs.forEach((def, i) => {
    const val = f[def.key] ?? 0;
    let barPct = 0;
    let displayVal = '';

    if (def.isDistance) {
      displayVal = val >= 5000 ? '>5 км' : val + ' м';
      barPct = Math.max(0, 100 - (val / 5000) * 100);
    } else {
      barPct = Math.min(100, (val / def.max) * 100);
      displayVal = val + ' ' + def.unit;
    }

    const barColor = def.inverse
      ? `hsl(${120 - barPct * 1.2}, 70%, 55%)`
      : `hsl(${Math.min(barPct * 1.2, 120)}, 70%, 55%)`;

    const row = document.createElement('div');
    row.className = 'factor-row';
    row.style.animationDelay = `${i * 0.055}s`;
    row.innerHTML = `
      <span class="factor-icon">${def.icon}</span>
      <div class="factor-info">
        <div class="factor-name">${def.name}</div>
        <div class="factor-bar-wrap">
          <div class="factor-bar" data-pct="${barPct}"
               style="width:0%;background:${barColor}"></div>
        </div>
      </div>
      <span class="factor-val">${displayVal}</span>
    `;
    factorsEl.appendChild(row);
  });

  // Анимируем прогресс-бары после вставки в DOM
  requestAnimationFrame(() => {
    factorsEl.querySelectorAll('.factor-bar').forEach(bar => {
      requestAnimationFrame(() => { bar.style.width = bar.dataset.pct + '%'; });
    });
  });
}

function closePopup() {
  document.getElementById('popupPanel').classList.remove('open');
  document.getElementById('popupBackdrop').classList.remove('visible');
  document.body.classList.remove('panel-open');
  try {
    if (map) {
      map.dragging.enable();
      map.touchZoom.enable();
      map.doubleClickZoom.enable();
      map.scrollWheelZoom.enable();
      if (map.keyboard && map.keyboard.enable) map.keyboard.enable();
    }
  } catch(e) { console.warn('Map enable failed', e); }
  currentH3 = null;
}

function updateSidebarSelection(score, color, factors) {
  document.getElementById('selectionPanel').style.display = 'block';
  const card  = document.getElementById('selectionCard');
  const lines = [
    ['☕ Кофеен рядом',  factors.coffee_shops_count    + ' шт'],
    ['🏠 Жилых зданий',  factors.residential_buildings + ' шт'],
    ['🚌 Остановок',     factors.bus_stops_count        + ' шт'],
    ['💳 Банкоматов',    factors.atm_count              + ' шт'],
    ['🎓 До вуза',       factors.university_distance    + ' м' ],
    ['🏢 Офисов',        factors.office_buildings       + ' шт'],
  ];
  card.innerHTML = `
    <div class="sel-score-row">
      <span class="sel-score-big" style="color:${color}">${score}</span>
      <span class="sel-score-max">/ 100</span>
    </div>
    ${lines.map(([n, v]) => `
      <div class="sel-factor">
        <span>${n}</span>
        <span class="sel-factor-val">${v}</span>
      </div>`).join('')}
  `;
}

// ── Анимация счётчика ──────────────────────────────────
function animateCounter(el, from, to, duration) {
  const start = performance.now();
  function step(now) {
    const t    = Math.min((now - start) / duration, 1);
    const ease = 1 - Math.pow(1 - t, 3);  // ease-out cubic
    el.textContent = Math.round(from + (to - from) * ease);
    if (t < 1) requestAnimationFrame(step);
  }
  requestAnimationFrame(step);
}

// ── Отправка оценки ────────────────────────────────────
async function sendFeedback(label) {
  if (!currentH3) return;
  const key = 'voted_' + currentH3;
  if (sessionStorage.getItem(key)) {
    showToast('Вы уже оценили это место');
    return;
  }

  try {
    const res = await fetch('/api/feedback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ h3_index: currentH3, label }),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    sessionStorage.setItem(key, '1');
    ['voteYes', 'voteNo'].forEach(id => {
      const btn = document.getElementById(id);
      btn.disabled = true;
      btn.classList.add('voted');
    });
    showToast(label === 1 ? '☕ Спасибо! Оценка учтена' : '✓ Спасибо! Оценка учтена');

    if (data.next_retrain_in !== undefined) updateRetrainBadge(data.next_retrain_in);
  } catch (err) {
    showToast('Ошибка отправки оценки', true);
  }
}



// ── Переключение режима ────────────────────────────────
function setMode(mode) {
  currentMode = mode;
  document.querySelectorAll('.mode-btn').forEach(btn =>
    btn.classList.toggle('active', btn.dataset.mode === mode)
  );
  document.getElementById('modeSwitcher').setAttribute('data-mode', mode);

  const actionsEl = document.getElementById('popupActions');
  if (actionsEl && currentH3) {
    // Не показываем кнопки голосования для водных зон
    const feat = allFeatures.find(f => f.properties.h3_index === currentH3);
    const isWater = feat && feat.properties.is_water;
    actionsEl.style.display = (!isWater && mode === 'rating') ? 'block' : 'none';
  }
}

// ── Toast-уведомление ──────────────────────────────────
let toastTimer = null;
function showToast(msg, isError = false) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.borderColor = isError ? 'var(--accent-red)' : 'var(--accent-teal)';
  el.classList.add('show');
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2800);
}

// ── Скрытие оверлея загрузки ───────────────────────────
function hideLoading() {
  const el = document.getElementById('mapLoading');
  el.classList.add('hidden');
  setTimeout(() => { el.style.display = 'none'; }, 600);
}

// ── Фильтр по минимальному баллу ──────────────────────
function initFilter() {
  const slider = document.getElementById('filterMin');
  const valEl  = document.getElementById('filterMinVal');

  function updateTrack() {
    const pct = parseInt(slider.value);
    slider.style.background =
      `linear-gradient(to right, var(--accent-gold) ${pct}%, var(--bg-card) ${pct}%)`;
    valEl.textContent = slider.value;
  }

  slider.addEventListener('input', () => {
    filterMin = parseInt(slider.value);
    updateTrack();
    renderHexagons(allFeatures);
  });

  updateTrack();
}

// ── Свайп вниз для закрытия панели на мобильных ────────
function initSwipeClose() {
  const panel = document.getElementById('popupPanel');
  let startY     = 0;
  let currentY   = 0;
  let isDragging = false;

  panel.addEventListener('touchstart', e => {
    // Начинаем свайп только если тач начался в верхней части панели (drag handle)
    if (e.touches[0].clientY - panel.getBoundingClientRect().top > 60) return;
    startY     = e.touches[0].clientY;
    isDragging = true;
    panel.style.transition = 'none';   // отключаем CSS-переход во время свайпа
  }, { passive: true });

  panel.addEventListener('touchmove', e => {
    if (!isDragging) return;
    currentY = e.touches[0].clientY;
    const dy = Math.max(0, currentY - startY);   // только вниз
    panel.style.transform = `translateY(${dy}px)`;
  }, { passive: true });

  panel.addEventListener('touchend', () => {
    if (!isDragging) return;
    isDragging = false;
    panel.style.transition = '';   // возвращаем CSS-переход

    const dy = currentY - startY;
    if (dy > 80) {
      closePopup();
    } else {
      // Возврат в открытое положение
      panel.style.transform = '';
    }
  });
}

// ── Клавиша Escape для закрытия панели ────────────────
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && currentH3) closePopup();
});

// ── Инициализация ──────────────────────────────────────
document.addEventListener('DOMContentLoaded', () => {
  initMap();
  initFilter();
  initSwipeClose();
  loadHeatmap();
});
