/**
 * 未来喫茶 — 歴代ボーダー一覧（#/borders）
 * 診断と同じ内蔵データ（border-rankings-data.js）を順位帯・バナー・ユニットで見る。
 */
const MiraiBorders = (function () {
  'use strict';

  const RANK_KEYS = ['10', '50', '100', '200', '500', '1000', '2000', '5000'];
  const UNIT_ORDER = ['レオニ', 'モモジャン', 'ビビバス', 'ワンダショ', 'ニーゴ', '混合', 'ワールズリンク'];
  const DEFAULT_RANK = '500';

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  function fmt(n) {
    if (typeof fmtNum === 'function') return fmtNum(n);
    return Math.round(Number(n) || 0).toLocaleString('ja-JP');
  }

  function ptLabel(n) {
    if (typeof PjskEngine !== 'undefined' && typeof PjskEngine.formatPtLabel === 'function') {
      return PjskEngine.formatPtLabel(n);
    }
    return fmt(n) + ' Pt';
  }

  function parseQuery() {
    const raw = location.hash.slice(1) || '';
    const i = raw.indexOf('?');
    return new URLSearchParams(i >= 0 ? raw.slice(i + 1) : '');
  }

  function parseState() {
    const q = parseQuery();
    let rank = String(q.get('rank') || DEFAULT_RANK);
    if (RANK_KEYS.indexOf(rank) < 0) rank = DEFAULT_RANK;
    const typeRaw = q.get('type');
    const type = typeRaw === 'unit' || typeRaw === 'banner' ? typeRaw : 'all';
    const value = String(q.get('value') || '').trim();
    const sort = q.get('sort') === 'asc' ? 'asc' : 'desc';
    return { rank, type, value, sort };
  }

  function writeHash(state) {
    const params = new URLSearchParams();
    params.set('rank', state.rank);
    if ((state.type === 'banner' || state.type === 'unit') && state.value) {
      params.set('type', state.type);
      params.set('value', state.value);
    }
    if (state.sort === 'asc') params.set('sort', 'asc');
    const next = '#/borders?' + params.toString();
    if (location.hash !== next) {
      history.replaceState(null, '', next);
    }
  }

  function sortUnits(units) {
    const idx = new Map(UNIT_ORDER.map((name, i) => [name, i]));
    return [...units].sort((a, b) => {
      const ia = idx.has(a) ? idx.get(a) : 999;
      const ib = idx.has(b) ? idx.get(b) : 999;
      if (ia !== ib) return ia - ib;
      return a.localeCompare(b, 'ja');
    });
  }

  function bannerList() {
    const list = (PjskEngine.borderData && PjskEngine.borderData.banners) || [];
    if (typeof PjskEngine.sortBannerList === 'function') {
      return PjskEngine.sortBannerList(list);
    }
    return [...list].sort((a, b) => a.localeCompare(b, 'ja'));
  }

  function unitList() {
    const list = (PjskEngine.borderData && PjskEngine.borderData.units) || [];
    return sortUnits(list);
  }

  function readForm() {
    const root = document.getElementById('bordersRoot');
    if (!root) return parseState();
    const rank = root.querySelector('input[name="bordersRank"]:checked')?.value || DEFAULT_RANK;
    const type = root.querySelector('#bordersFilterType')?.value || 'all';
    const value = root.querySelector('#bordersFilterValue')?.value || '';
    const sort = root.querySelector('#bordersSort')?.value === 'asc' ? 'asc' : 'desc';
    return { rank, type, value, sort };
  }

  function filterRows(rows, state) {
    let list = rows.slice();
    if (state.type === 'banner' && state.value) {
      list = list.filter((row) => row.banner === state.value);
    } else if (state.type === 'unit' && state.value) {
      list = list.filter((row) => row.unit === state.value);
    }
    list.sort((a, b) => state.sort === 'asc' ? a.points - b.points : b.points - a.points);
    return list;
  }

  function fillValueOptions(type, selected) {
    const sel = document.getElementById('bordersFilterValue');
    const wrap = document.getElementById('bordersFilterValueWrap');
    if (!sel || !wrap) return;
    if (type !== 'banner' && type !== 'unit') {
      wrap.hidden = true;
      sel.innerHTML = '';
      return;
    }
    wrap.hidden = false;
    const labelEl = document.getElementById('bordersFilterValueLabel');
    if (labelEl) labelEl.textContent = type === 'unit' ? 'ユニット' : 'バナーキャラクター';
    const list = type === 'unit' ? unitList() : bannerList();
    sel.innerHTML = list.map((name) => {
      const picked = name === selected ? ' selected' : '';
      return '<option value="' + esc(name) + '"' + picked + '>' + esc(name) + '</option>';
    }).join('');
    if (selected && list.indexOf(selected) < 0 && list.length) {
      sel.selectedIndex = 0;
    }
  }

  function metaText(row) {
    const parts = [];
    if (row.eventType) parts.push(row.eventType);
    parts.push(row.banner ? row.banner : 'バナーなし');
    if (row.unit) parts.push(row.unit);
    if (row.days) parts.push(row.days);
    return parts.join(' · ');
  }

  function statsOf(rows) {
    if (!rows.length) return null;
    let max = rows[0].points;
    let min = rows[0].points;
    let sum = 0;
    for (let i = 0; i < rows.length; i++) {
      const p = rows[i].points;
      if (p > max) max = p;
      if (p < min) min = p;
      sum += p;
    }
    return {
      count: rows.length,
      max,
      min,
      avg: Math.round(sum / rows.length),
    };
  }

  function renderList() {
    const listEl = document.getElementById('bordersList');
    const summaryEl = document.getElementById('bordersSummary');
    const hintEl = document.getElementById('bordersHint');
    if (!listEl || !summaryEl) return;

    const state = readForm();
    writeHash(state);

    const sheet = PjskEngine.borderData && PjskEngine.borderData.ranks
      ? PjskEngine.borderData.ranks[state.rank]
      : null;
    if (!sheet) {
      summaryEl.textContent = '';
      listEl.innerHTML = '<div class="info-box"><p>この順位帯のデータがありません。</p></div>';
      if (hintEl) hintEl.hidden = true;
      return;
    }

    const rows = filterRows(sheet, state);
    const stats = statsOf(rows);
    const source = PjskEngine.borderData.source || '';
    const rankLabel = 'TOP ' + state.rank;

    if (!stats) {
      summaryEl.innerHTML = '<p class="borders-summary__count"><strong>0</strong> 件</p>';
      listEl.innerHTML = '<div class="info-box"><p>一致するイベントがありません。絞り込みを変えてみてください。</p></div>';
    } else {
      summaryEl.innerHTML =
        '<p class="borders-summary__count"><strong>' + fmt(stats.count) + '</strong> 件（' + esc(rankLabel) + '）</p>' +
        '<dl class="borders-summary__stats">' +
        '<div><dt>最高</dt><dd>' + esc(ptLabel(stats.max)) + '</dd></div>' +
        '<div><dt>最低</dt><dd>' + esc(ptLabel(stats.min)) + '</dd></div>' +
        '<div><dt>平均</dt><dd>' + esc(ptLabel(stats.avg)) + '</dd></div>' +
        '</dl>' +
        (source ? '<p class="borders-summary__source">出典: ' + esc(source) + '</p>' : '');

      listEl.innerHTML =
        '<ol class="borders-list">' +
        rows.map((row) => (
          '<li class="borders-row">' +
            '<div class="borders-row__main">' +
              '<p class="borders-row__name">' + esc(row.eventName) + '</p>' +
              '<p class="borders-row__meta">' + esc(metaText(row)) + '</p>' +
            '</div>' +
            '<div class="borders-row__pts">' +
              '<p class="borders-row__display">' + esc(row.pointsDisplay || ptLabel(row.points)) + '</p>' +
              '<p class="borders-row__exact">' + fmt(row.points) + ' Pt</p>' +
            '</div>' +
          '</li>'
        )).join('') +
        '</ol>';
    }

    if (hintEl) {
      const filtered = (state.type === 'banner' || state.type === 'unit') && state.value;
      hintEl.hidden = !filtered;
      if (filtered) {
        const label = state.type === 'unit' ? 'ユニット' : 'バナー';
        hintEl.textContent = 'イベラン診断の推定Ptは、' + label + '「' + state.value
          + '」の ' + rankLabel + ' をポイント上位5件で平均した値です。';
      }
    }
  }

  function bind() {
    const root = document.getElementById('bordersRoot');
    if (!root || root.dataset.bound === '1') return;
    root.dataset.bound = '1';
    root.addEventListener('change', (e) => {
      const t = e.target;
      if (!t) return;
      if (t.id === 'bordersFilterType') {
        fillValueOptions(t.value, '');
      }
      renderList();
    });
  }

  function paintForm(state) {
    const root = document.getElementById('bordersRoot');
    if (!root) return;
    const rankInput = root.querySelector('input[name="bordersRank"][value="' + state.rank + '"]');
    if (rankInput) rankInput.checked = true;
    const typeSel = root.querySelector('#bordersFilterType');
    if (typeSel) typeSel.value = state.type;
    const sortSel = root.querySelector('#bordersSort');
    if (sortSel) sortSel.value = state.sort;
    fillValueOptions(state.type, state.value);
  }

  function renderError(message) {
    const root = document.getElementById('bordersRoot');
    if (!root) return;
    root.innerHTML = '<div class="info-box"><p>' + esc(message) + '</p></div>';
  }

  function init() {
    const root = document.getElementById('bordersRoot');
    if (!root) return;

    if (typeof PjskEngine === 'undefined' || typeof PjskEngine.ensureBorderData !== 'function') {
      renderError('ボーダーデータを読み込めません。ページを再読み込みしてください。');
      return;
    }
    if (!PjskEngine.ensureBorderData()) {
      renderError('ボーダーデータが読み込めません（border-rankings-data.js を確認）。');
      return;
    }

    const state = parseState();
    paintForm(state);
    bind();
    renderList();

    if (typeof PjskEngine.loadBorderOverlay === 'function') {
      PjskEngine.loadBorderOverlay()
        .then(() => {
          if (!document.getElementById('bordersRoot')) return;
          const current = readForm();
          fillValueOptions(current.type, current.value);
          renderList();
        })
        .catch(() => {});
    }
  }

  return { init };
})();

window.MiraiBorders = MiraiBorders;
