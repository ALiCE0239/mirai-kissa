/**
 * 未来喫茶 — みんなで埋めようチアフルビンゴ！
 *
 * ホームの 25x25 共同ビンゴ、過去ビンゴ、マイページの 5x5 個人ビンゴ。
 * 楽曲・ジャケットは data/song-master.json と img/jackets/、
 * 埋め状況と個人ビンゴは Firestore。
 */
const MiraiCheerfulBingo = (function () {
  'use strict';

  const SIZE = 25;
  const PERSONAL = 5;
  const FREE = 'FREE';
  const LOCAL_KEY = 'miraiCheerfulPersonalBingo';

  let songMaster = null;
  let bingoData = null;
  let fillUnsub = null;

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function jacketSrc(song) {
    if (!song) return '';
    if (song.jacketUrl) return song.jacketUrl;
    if (song.jacket) return song.jacket;
    if (song.id) return 'img/jackets/' + song.id + '.webp';
    return '';
  }

  async function fb() {
    return window.MiraiFirebaseReady ? await window.MiraiFirebaseReady : null;
  }

  function currentUser() {
    return window.MiraiAuth && MiraiAuth.getUser ? MiraiAuth.getUser() : null;
  }

  function isLocalGuest() {
    return !!(window.MiraiAuth && MiraiAuth.isLocalGuest && MiraiAuth.isLocalGuest());
  }

  async function loadJson(url) {
    const res = await fetch(url, { cache: 'no-store' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    return res.json();
  }

  async function loadSongMaster() {
    if (songMaster) return songMaster;
    if (window.MIRAI_SONG_MASTER && Array.isArray(window.MIRAI_SONG_MASTER.songs)) {
      songMaster = window.MIRAI_SONG_MASTER;
    } else {
      songMaster = await loadJson('data/song-master.json');
    }
    try {
      const remote = await loadRemoteSongMaster();
      if (remote && remote.songs && remote.songs.length) {
        const localLimited = {};
        ((songMaster && songMaster.songs) || []).forEach((s) => {
          if (s && s.limited) localLimited[s.id] = true;
        });
        (remote.songs || []).forEach((s) => {
          if (s && localLimited[s.id]) s.limited = true;
        });
        if ((!remote.limitedSongIds || !remote.limitedSongIds.length) && songMaster && songMaster.limitedSongIds) {
          remote.limitedSongIds = songMaster.limitedSongIds;
        }
        songMaster = remote;
      }
    } catch (e) {
      console.warn('[bingo] Firestore 楽曲マスタを使えません:', e);
    }
    return songMaster;
  }

  async function loadRemoteSongMaster() {
    const f = await fb();
    if (!f || !f.configured) return null;
    const { doc, getDoc, collection, getDocs } = f.dbFns;
    const meta = await getDoc(doc(f.db, 'gameData', 'songMaster'));
    if (!meta.exists()) return null;
    const info = meta.data() || {};
    const chunkCount = parseInt(info.chunkCount, 10) || 0;
    if (!chunkCount) return null;
    const songs = [];
    for (let i = 0; i < chunkCount; i++) {
      const snap = await getDoc(doc(f.db, 'gameData', 'songMaster', 'chunks', String(i)));
      if (snap.exists() && Array.isArray(snap.data().songs)) songs.push.apply(songs, snap.data().songs);
    }
    if (!songs.length) {
      const col = await getDocs(collection(f.db, 'gameData', 'songMaster', 'chunks'));
      col.forEach((d) => {
        if (Array.isArray(d.data().songs)) songs.push.apply(songs, d.data().songs);
      });
    }
    if (!songs.length) return null;
    return { updatedAt: info.updatedAt, songCount: songs.length, songs: songs };
  }

  async function loadBingoData() {
    if (bingoData) return bingoData;
    if (window.MIRAI_CHEERFUL_BINGO_DATA) {
      bingoData = window.MIRAI_CHEERFUL_BINGO_DATA;
      return bingoData;
    }
    const index = await loadJson('data/cheerful-bingos/index.json');
    const boards = {};
    const ids = (index.bingos || []).map((b) => b.id).filter(Boolean);
    for (let i = 0; i < ids.length; i++) {
      try {
        boards[ids[i]] = await loadJson('data/cheerful-bingos/' + ids[i] + '.json');
      } catch (e) {
        console.warn('[bingo] 盤面を読めません:', ids[i], e);
      }
    }
    bingoData = { index: index, boards: boards };
    return bingoData;
  }

  async function loadRemoteBoard(bingoId) {
    const f = await fb();
    if (!f || !f.configured || !bingoId) return null;
    const { doc, getDoc } = f.dbFns;
    const snap = await getDoc(doc(f.db, 'cheerfulBingos', bingoId));
    return snap.exists() ? snap.data() : null;
  }

  async function currentBoard() {
    const data = await loadBingoData();
    let id = data.index && data.index.currentId;
    try {
      const f = await fb();
      if (f && f.configured) {
        const { doc, getDoc } = f.dbFns;
        const cur = await getDoc(doc(f.db, 'cheerfulBingos', 'current'));
        if (cur.exists() && cur.data().currentId) id = cur.data().currentId;
      }
    } catch (e) { /* 静的データを使う */ }
    if (!id) return null;
    const remote = await loadRemoteBoard(id).catch(() => null);
    if (remote && Array.isArray(remote.cells) && remote.cells.length === SIZE * SIZE) return remote;
    return (data.boards && data.boards[id]) || null;
  }

  async function boardById(bingoId) {
    const remote = await loadRemoteBoard(bingoId).catch(() => null);
    if (remote && Array.isArray(remote.cells)) return remote;
    const data = await loadBingoData();
    if (data.boards && data.boards[bingoId]) return data.boards[bingoId];
    try {
      return await loadJson('data/cheerful-bingos/' + bingoId + '.json');
    } catch (e) {
      return null;
    }
  }

  function songsForCutoff(master, cutoffIso) {
    const cutoff = cutoffIso ? Date.parse(cutoffIso) : Date.now();
    const limitedIds = {};
    (master.limitedSongIds || []).forEach((id) => { limitedIds[id] = true; });
    return (master.songs || []).filter((s) => {
      const pub = Number(s.publishedAt) || 0;
      return pub && pub <= cutoff && !s.jacketMissing && !s.limited && !limitedIds[s.id];
    });
  }

  function localFillsKey(bingoId) {
    return 'miraiCheerfulFills:' + bingoId;
  }

  function readLocalFills(bingoId) {
    try {
      return JSON.parse(localStorage.getItem(localFillsKey(bingoId)) || '{}') || {};
    } catch (e) {
      return {};
    }
  }

  function writeLocalFills(bingoId, fills) {
    localStorage.setItem(localFillsKey(bingoId), JSON.stringify(fills || {}));
  }

  function fillTimeMs(filledAt) {
    if (!filledAt) return Date.now();
    if (typeof filledAt.toDate === 'function') return filledAt.toDate().getTime();
    if (filledAt.seconds) return filledAt.seconds * 1000;
    const n = Date.parse(filledAt);
    return Number.isFinite(n) ? n : Date.now();
  }

  function formatFillTime(filledAt) {
    const d = new Date(fillTimeMs(filledAt));
    const pad = (n) => String(n).padStart(2, '0');
    return d.getFullYear() + '/' + pad(d.getMonth() + 1) + '/' + pad(d.getDate()) +
      ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
  }

  async function loadFills(bingoId) {
    const fills = {};
    if (!bingoId) return fills;
    if (isLocalGuest()) {
      return readLocalFills(bingoId);
    }
    const f = await fb();
    if (!f || !f.configured) return fills;
    try {
      const { collection, getDocs } = f.dbFns;
      const snap = await getDocs(collection(f.db, 'cheerfulBingos', bingoId, 'fills'));
      snap.forEach((d) => {
        fills[d.id] = d.data();
      });
    } catch (e) {
      console.warn('[bingo] 埋め状況の取得に失敗:', e);
    }
    return fills;
  }

  function watchFills(bingoId, onChange) {
    stopWatch();
    if (isLocalGuest()) return;
    fb().then((f) => {
      if (!f || !f.configured || !f.dbFns.onSnapshot) return;
      const { collection, onSnapshot } = f.dbFns;
      fillUnsub = onSnapshot(collection(f.db, 'cheerfulBingos', bingoId, 'fills'), (snap) => {
        const fills = {};
        snap.forEach((d) => { fills[d.id] = d.data(); });
        onChange(fills);
      }, (err) => console.warn('[bingo] fills watch:', err));
    }).catch(() => {});
  }

  function stopWatch() {
    if (typeof fillUnsub === 'function') {
      try { fillUnsub(); } catch (e) {}
    }
    fillUnsub = null;
  }

  function fillCount(board, fills) {
    if (!board || !board.cells) return 0;
    let n = 0;
    board.cells.forEach((c) => {
      if (fills[String(c.id)]) n += 1;
    });
    return n;
  }

  function bingoLines(size, isFilled) {
    let lines = 0;
    for (let r = 0; r < size; r++) {
      let ok = true;
      for (let c = 0; c < size; c++) if (!isFilled(r, c)) ok = false;
      if (ok) lines += 1;
    }
    for (let c = 0; c < size; c++) {
      let ok = true;
      for (let r = 0; r < size; r++) if (!isFilled(r, c)) ok = false;
      if (ok) lines += 1;
    }
    let d1 = true;
    let d2 = true;
    for (let i = 0; i < size; i++) {
      if (!isFilled(i, i)) d1 = false;
      if (!isFilled(i, size - 1 - i)) d2 = false;
    }
    if (d1) lines += 1;
    if (d2) lines += 1;
    return lines;
  }

  function communityLines(board, fills) {
    return bingoLines(SIZE, (r, c) => {
      const cell = board.cells[r * SIZE + c];
      return !!(cell && fills[String(cell.id)]);
    });
  }

  function renderCommunityGrid(board, fills, opts) {
    const compact = !!(opts && opts.compact);
    const cells = (board.cells || []).map((cell) => {
      const fill = fills[String(cell.id)];
      const filled = !!fill;
      const src = jacketSrc(cell);
      return (
        '<button type="button" class="bingo25-cell' + (filled ? ' is-filled' : '') + '" data-song-id="' + esc(cell.id) + '" title="' + esc(cell.name) + '">' +
          (src ? '<img src="' + esc(src) + '" alt="" loading="lazy" decoding="async">' : '<span class="bingo25-cell__ph"></span>') +
          (filled ? '<span class="bingo25-cell__user">' + esc(fill.displayName || '') + '</span>' : '') +
        '</button>'
      );
    }).join('');
    return '<div class="bingo25-wrap' + (compact ? ' bingo25-wrap--compact' : '') + '"><div class="bingo25-grid">' + cells + '</div></div>';
  }

  function bindGridDetail(root, board, fills) {
    const detail = root.querySelector('[data-bingo-detail]');
    if (!detail) return;
    root.querySelectorAll('.bingo25-cell').forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = btn.getAttribute('data-song-id');
        const cell = (board.cells || []).find((c) => String(c.id) === String(id));
        const fill = fills[String(id)];
        if (!cell) return;
        detail.hidden = false;
        detail.innerHTML =
          '<img src="' + esc(jacketSrc(cell)) + '" alt="">' +
          '<div><strong>' + esc(cell.name) + '</strong>' +
          (fill
            ? '<p>最初に埋めた人: ' + esc(fill.displayName || '名無し') + '</p>'
            : '<p>まだ埋まっていません</p>') +
          '</div>';
      });
    });
  }

  function boardMetaHtml(board, fills) {
    const filled = fillCount(board, fills);
    const lines = communityLines(board, fills);
    const event = board.eventName || board.title || 'チアフルビンゴ';
    return (
      '<div class="bingo-meta">' +
        '<p class="bingo-meta__event">' + esc(event) + '</p>' +
        '<p class="bingo-meta__stat">埋まった曲 <strong>' + filled + '</strong> / 625　ビンゴ <strong>' + lines + '</strong></p>' +
        '<p class="form-hint">開催日までに実装された楽曲から 25×25 マス。個人ビンゴで埋めた曲がこの盤面にあれば色がつき、一番早い人の名前が載ります。</p>' +
      '</div>'
    );
  }

  function actionHtml() {
    const user = currentUser();
    return (
      '<div class="bingo-actions">' +
        (user
          ? '<a href="#/mypage/bingo" class="btn btn-primary" data-link>個人ビンゴを作る・埋める</a>'
          : '<a href="#/login" class="btn btn-primary" data-link>ログインして個人ビンゴを作る</a>') +
        '<a href="#/bingo/past" class="btn btn-secondary" data-link>過去のビンゴを見る</a>' +
        '<a href="#/bingo" class="btn btn-secondary" data-link>大きく見る</a>' +
      '</div>'
    );
  }

  async function renderHome(root) {
    if (!root) return;
    root.innerHTML = '<p class="text-muted">チアフルビンゴを読み込み中…</p>';
    try {
      await loadSongMaster();
      const board = await currentBoard();
      if (!board) {
        root.innerHTML =
          '<div class="info-box"><p>次のチアフルビンゴは毎月30日 0:00 に公開されます。</p>' +
          '<p class="mt-1"><a href="#/bingo/past" data-link>過去のビンゴを見る</a></p></div>';
        return;
      }
      const fills = await loadFills(board.id);
      const paint = (nextFills) => {
        root.innerHTML =
          boardMetaHtml(board, nextFills) +
          renderCommunityGrid(board, nextFills, { compact: true }) +
          '<div class="bingo-detail" data-bingo-detail hidden></div>' +
          actionHtml();
        bindGridDetail(root, board, nextFills);
      };
      paint(fills);
      watchFills(board.id, paint);
    } catch (e) {
      console.error(e);
      root.innerHTML = '<div class="info-box"><p>チアフルビンゴを読み込めませんでした。再読み込みしてください。</p></div>';
    }
  }

  async function initHome() {
    const root = document.getElementById('homeBingoRoot');
    await renderHome(root);
  }

  async function initBoardPage() {
    const root = document.getElementById('bingoPageRoot');
    if (!root) return;
    await renderHome(root);
  }

  async function initPastList() {
    const root = document.getElementById('bingoPastRoot');
    if (!root) return;
    root.innerHTML = '<p class="text-muted">読み込み中…</p>';
    try {
      const data = await loadBingoData();
      const currentId = data.index && data.index.currentId;
      const items = (data.index && data.index.bingos) || [];
      if (!items.length) {
        root.innerHTML = '<div class="info-box"><p>まだ過去のビンゴはありません。</p></div>';
        return;
      }
      root.innerHTML = '<div class="bingo-past-list">' + items.map((item) => {
        const current = item.id === currentId;
        return (
          '<a class="bingo-past-card" href="#/bingo/past/' + esc(item.id) + '" data-link>' +
            '<strong>' + esc(item.eventName || item.title) + '</strong>' +
            '<span>' + esc((item.periodStart || '').slice(0, 10)) + (current ? ' ・ 開催中' : '') + '</span>' +
          '</a>'
        );
      }).join('') + '</div>';
    } catch (e) {
      root.innerHTML = '<div class="info-box"><p>過去のビンゴを読み込めませんでした。</p></div>';
    }
  }

  async function initPastBoard(params) {
    const root = document.getElementById('bingoPastDetailRoot');
    if (!root) return;
    const id = params && params.id;
    root.innerHTML = '<p class="text-muted">読み込み中…</p>';
    const board = await boardById(id);
    if (!board) {
      root.innerHTML = '<div class="info-box"><p>このビンゴは見つかりませんでした。</p></div>';
      return;
    }
    const fills = await loadFills(board.id);
    root.innerHTML =
      boardMetaHtml(board, fills) +
      renderCommunityGrid(board, fills, { compact: false }) +
      '<div class="bingo-detail" data-bingo-detail hidden></div>';
    bindGridDetail(root, board, fills);
  }

  function emptyPersonalCells() {
    const cells = [];
    for (let i = 0; i < PERSONAL * PERSONAL; i++) {
      cells.push(i === 12 ? FREE : '');
    }
    return cells;
  }

  function localPersonalKey(bingoId) {
    return LOCAL_KEY + ':' + bingoId;
  }

  async function loadPersonal(bingoId) {
    const user = currentUser();
    if (!user) return null;
    if (isLocalGuest()) {
      try {
        return JSON.parse(localStorage.getItem(localPersonalKey(bingoId)) || 'null');
      } catch (e) {
        return null;
      }
    }
    const f = await fb();
    if (!f || !f.configured) return null;
    const { doc, getDoc } = f.dbFns;
    const snap = await getDoc(doc(f.db, 'users', user.uid, 'cheerfulBingos', bingoId));
    return snap.exists() ? snap.data() : null;
  }

  async function savePersonal(bingoId, data) {
    const user = currentUser();
    if (!user) throw new Error('ログインしてください。');
    if (isLocalGuest()) {
      localStorage.setItem(localPersonalKey(bingoId), JSON.stringify(data));
      return;
    }
    const f = await fb();
    if (!f || !f.configured) throw new Error('Firebase が未設定です。');
    const { doc, setDoc, serverTimestamp } = f.dbFns;
    await setDoc(doc(f.db, 'users', user.uid, 'cheerfulBingos', bingoId), Object.assign({}, data, {
      bingoId: bingoId,
      updatedAt: serverTimestamp(),
    }), { merge: true });
  }

  async function displayNameFor(user) {
    if (!user) return '名無し';
    if (isLocalGuest()) return 'ゲスト（ローカル）';
    try {
      const f = await fb();
      const { doc, getDoc } = f.dbFns;
      const snap = await getDoc(doc(f.db, 'users', user.uid, 'sns', 'linkHub'));
      const name = snap.exists() ? String(snap.data().displayName || '').trim() : '';
      if (name) return name.slice(0, 30);
    } catch (e) {}
    return (user.displayName || '名無し').slice(0, 30);
  }

  async function claimFill(board, songId) {
    const user = currentUser();
    const result = { onBoard: false, claimed: false, fill: null };
    if (!user) return result;
    const onBoard = (board.cells || []).some((c) => Number(c.id) === Number(songId));
    result.onBoard = onBoard;
    if (!onBoard) return result;
    const name = await displayNameFor(user);
    if (isLocalGuest()) {
      const fills = readLocalFills(board.id);
      const key = String(songId);
      if (!fills[key]) {
        fills[key] = {
          uid: user.uid,
          displayName: name,
          songId: Number(songId),
          filledAt: new Date().toISOString(),
        };
        writeLocalFills(board.id, fills);
        result.claimed = true;
      }
      result.fill = fills[key];
      return result;
    }
    const f = await fb();
    if (!f || !f.configured) return result;
    const { doc, getDoc, runTransaction, serverTimestamp } = f.dbFns;
    const ref = doc(f.db, 'cheerfulBingos', board.id, 'fills', String(songId));
    try {
      await runTransaction(f.db, async (tx) => {
        const snap = await tx.get(ref);
        if (snap.exists()) {
          result.fill = snap.data();
          return;
        }
        const payload = {
          uid: user.uid,
          displayName: name,
          songId: Number(songId),
          filledAt: serverTimestamp(),
        };
        tx.set(ref, payload);
        result.claimed = true;
        result.fill = Object.assign({}, payload, { filledAt: new Date().toISOString() });
      });
      if (!result.fill) {
        const snap = await getDoc(ref);
        if (snap.exists()) result.fill = snap.data();
      }
    } catch (e) {
      console.warn('[bingo] 共同ビンゴへの反映に失敗:', e);
    }
    return result;
  }

  function personalPlayed(card, songId, fills) {
    if (!songId || songId === FREE) return false;
    if (card.filled && card.filled[String(songId)]) return true;
    return !!(fills && fills[String(songId)]);
  }

  function personalLines(card, fills) {
    return bingoLines(PERSONAL, (r, c) => {
      const i = r * PERSONAL + c;
      const song = card.cells[i];
      if (song === FREE) return true;
      return personalPlayed(card, song, fills);
    });
  }

  function renderPersonalGrid(card, masterById, fills, confirmed) {
    return '<div class="bingo5-grid">' + card.cells.map((songId, i) => {
      if (songId === FREE) {
        return '<div class="bingo5-cell is-free"><span>FREE</span></div>';
      }
      const song = songId ? masterById[songId] : null;
      const community = songId && fills ? fills[String(songId)] : null;
      const played = confirmed && personalPlayed(card, songId, fills);
      const src = song ? jacketSrc(song) : '';
      return (
        '<button type="button" class="bingo5-cell' + (played ? ' is-filled' : '') + (song ? '' : ' is-empty') + '" data-idx="' + i + '">' +
          (src ? '<img src="' + esc(src) + '" alt="">' : '<span>' + (song ? esc(song.name) : '＋') + '</span>') +
          (played ? '<b class="bingo5-cell__played">プレイ済み</b>' : '') +
          (song ? '<em>' + esc(song.name) + '</em>' : '') +
          (played && community ? '<small class="bingo5-cell__who">' + esc(community.displayName || '名無し') + '</small>' : '') +
        '</button>'
      );
    }).join('') + '</div>';
  }

  function reflectedHtml(card) {
    const items = Array.isArray(card.reflected) ? card.reflected : [];
    if (!items.length) return '';
    return (
      '<div class="bingo-reflect" id="bingoReflectNotice">' +
        '<p><strong>おめでとうございます。この楽曲は共同ビンゴに反映されました</strong></p>' +
        '<ul>' + items.map((item) =>
          '<li>' + esc(item.name || '') + '　' + esc(item.timeText || formatFillTime(item.at)) + '</li>'
        ).join('') + '</ul>' +
      '</div>'
    );
  }

  function askPlayConfirm(songName) {
    return new Promise((resolve) => {
      const prev = document.getElementById('bingoPlayConfirm');
      if (prev) prev.remove();
      const wrap = document.createElement('div');
      wrap.id = 'bingoPlayConfirm';
      wrap.className = 'bingo-confirm';
      wrap.innerHTML =
        '<div class="bingo-confirm__panel" role="dialog" aria-modal="true" aria-labelledby="bingoPlayConfirmTitle">' +
          '<p class="bingo-confirm__title" id="bingoPlayConfirmTitle">プレイ済みにしますか？</p>' +
          '<p class="bingo-confirm__song">' + esc(songName || 'この楽曲') + '</p>' +
          '<p class="bingo-confirm__hint">誤タップのときはキャンセルしてください。</p>' +
          '<div class="bingo-confirm__actions">' +
            '<button type="button" class="btn btn-secondary" id="bingoPlayCancel">キャンセル</button>' +
            '<button type="button" class="btn btn-primary" id="bingoPlayOk">プレイ済みにする</button>' +
          '</div>' +
        '</div>';
      document.body.appendChild(wrap);

      const finish = (ok) => {
        document.removeEventListener('keydown', onKey);
        wrap.remove();
        resolve(ok);
      };
      const onKey = (e) => {
        if (e.key === 'Escape') finish(false);
      };
      document.addEventListener('keydown', onKey);
      wrap.querySelector('#bingoPlayCancel').addEventListener('click', () => finish(false));
      wrap.querySelector('#bingoPlayOk').addEventListener('click', () => finish(true));
      wrap.addEventListener('click', (e) => {
        if (e.target === wrap) finish(false);
      });
      wrap.querySelector('#bingoPlayOk').focus();
    });
  }

  function loadImage(src) {
    return new Promise((resolve) => {
      if (!src) {
        resolve(null);
        return;
      }
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => resolve(null);
      img.src = src;
    });
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    const radius = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
  }

  function drawCover(ctx, img, x, y, w, h) {
    const ir = img.width / Math.max(img.height, 1);
    const r = w / Math.max(h, 1);
    let sx = 0;
    let sy = 0;
    let sw = img.width;
    let sh = img.height;
    if (ir > r) {
      sw = img.height * r;
      sx = (img.width - sw) / 2;
    } else {
      sh = img.width / r;
      sy = (img.height - sh) / 2;
    }
    ctx.drawImage(img, sx, sy, sw, sh, x, y, w, h);
  }

  function fitText(ctx, text, maxWidth) {
    const raw = String(text || '');
    if (ctx.measureText(raw).width <= maxWidth) return raw;
    let t = raw;
    while (t.length && ctx.measureText(t + '…').width > maxWidth) t = t.slice(0, -1);
    return t ? t + '…' : '';
  }

  async function exportPersonalBingoImage(card, masterById, fills, board, user) {
    const size = 1080;
    const pad = 56;
    const gap = 14;
    const grid = size - pad * 2;
    const cell = (grid - gap * 4) / 5;
    const headerH = 168;
    const footerH = 88;
    const canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = headerH + grid + footerH;
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('画像の生成に失敗しました');

    ctx.fillStyle = '#f8fafc';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = '#0f766e';
    ctx.fillRect(0, 0, canvas.width, 12);

    const userName = await displayNameFor(user);
    ctx.fillStyle = '#0f172a';
    ctx.font = '700 28px "Hiragino Sans", "Noto Sans JP", sans-serif';
    ctx.fillText('未来喫茶  個人ビンゴ', pad, 58);
    ctx.font = '700 36px "Hiragino Sans", "Noto Sans JP", sans-serif';
    ctx.fillText(fitText(ctx, board.eventName || board.title || 'チアフルビンゴ', size - pad * 2), pad, 104);
    ctx.fillStyle = '#475569';
    ctx.font = '500 24px "Hiragino Sans", "Noto Sans JP", sans-serif';
    ctx.fillText(fitText(ctx, userName + '  ・  ビンゴ ' + personalLines(card, fills), size - pad * 2), pad, 142);

    const images = await Promise.all(card.cells.map((songId) => {
      if (!songId || songId === FREE) return Promise.resolve(null);
      return loadImage(jacketSrc(masterById[songId]));
    }));

    for (let i = 0; i < 25; i++) {
      const col = i % 5;
      const row = Math.floor(i / 5);
      const x = pad + col * (cell + gap);
      const y = headerH + row * (cell + gap);
      const songId = card.cells[i];
      roundRectPath(ctx, x, y, cell, cell, 18);
      ctx.save();
      ctx.clip();

      if (songId === FREE) {
        const g = ctx.createLinearGradient(x, y, x + cell, y + cell);
        g.addColorStop(0, '#34d399');
        g.addColorStop(1, '#38bdf8');
        ctx.fillStyle = g;
        ctx.fillRect(x, y, cell, cell);
        ctx.fillStyle = '#fff';
        ctx.font = '800 36px "Hiragino Sans", "Noto Sans JP", sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('FREE', x + cell / 2, y + cell / 2 + 12);
        ctx.textAlign = 'left';
      } else {
        ctx.fillStyle = '#e2e8f0';
        ctx.fillRect(x, y, cell, cell);
        if (images[i]) drawCover(ctx, images[i], x, y, cell, cell);
        const song = masterById[songId] || {};
        const played = personalPlayed(card, songId, fills);
        const community = fills && songId ? fills[String(songId)] : null;
        if (played) {
          ctx.fillStyle = 'rgba(16, 185, 129, 0.28)';
          ctx.fillRect(x, y, cell, cell);
        }
        ctx.fillStyle = 'rgba(15, 23, 42, 0.62)';
        ctx.fillRect(x, y + cell - 42, cell, 42);
        ctx.fillStyle = '#fff';
        ctx.font = '700 18px "Hiragino Sans", "Noto Sans JP", sans-serif';
        ctx.fillText(fitText(ctx, song.name || '', cell - 16), x + 8, y + cell - 16);
        if (played) {
          ctx.fillStyle = '#059669';
          roundRectPath(ctx, x + 10, y + 10, 92, 28, 14);
          ctx.fill();
          ctx.fillStyle = '#fff';
          ctx.font = '800 16px "Hiragino Sans", "Noto Sans JP", sans-serif';
          ctx.fillText('プレイ済み', x + 18, y + 30);
          if (community) {
            ctx.font = '700 15px "Hiragino Sans", "Noto Sans JP", sans-serif';
            const who = fitText(ctx, community.displayName || '名無し', cell - 28);
            const whoW = Math.min(cell - 20, ctx.measureText(who).width + 16);
            ctx.fillStyle = 'rgba(15, 23, 42, 0.72)';
            roundRectPath(ctx, x + 10, y + 44, whoW, 24, 12);
            ctx.fill();
            ctx.fillStyle = '#fff';
            ctx.fillText(who, x + 18, y + 61);
          }
        }
      }
      ctx.restore();
      if (personalPlayed(card, songId, fills) && songId !== FREE) {
        ctx.strokeStyle = '#10b981';
        ctx.lineWidth = 6;
        roundRectPath(ctx, x + 3, y + 3, cell - 6, cell - 6, 16);
        ctx.stroke();
      }
    }

    ctx.fillStyle = '#64748b';
    ctx.font = '500 20px "Hiragino Sans", "Noto Sans JP", sans-serif';
    ctx.fillText('プロジェクトセカイ非公式  ・  未来喫茶', pad, canvas.height - 36);

    const blob = await new Promise((resolve, reject) => {
      canvas.toBlob((b) => {
        if (b) resolve(b);
        else reject(new Error('画像の生成に失敗しました'));
      }, 'image/png');
    });
    const date = new Date().toISOString().slice(0, 10).replace(/-/g, '');
    const filename = 'mirai-kissa-personal-bingo-' + date + '.png';
    const file = new File([blob], filename, { type: 'image/png' });
    if (navigator.share && navigator.canShare && navigator.canShare({ files: [file] })) {
      try {
        await navigator.share({ files: [file], title: '個人ビンゴ' });
        return filename;
      } catch (e) {
        if (e && e.name === 'AbortError') return filename;
      }
    }
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.rel = 'noopener';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 4000);
    return filename;
  }

  function pickerHtml(songs, selected) {
    const opts = songs.map((s) => {
      const sel = String(s.id) === String(selected) ? ' selected' : '';
      return '<option value="' + s.id + '"' + sel + '>' + esc(s.name) + '</option>';
    }).join('');
    return (
      '<div class="bingo-picker" id="bingoPicker" hidden>' +
        '<label>楽曲リストから選ぶ</label>' +
        '<input type="search" class="form-input" id="bingoSongSearch" placeholder="曲名で検索">' +
        '<select class="form-input" id="bingoSongSelect" size="8"><option value="">選択してください</option>' + opts + '</select>' +
        '<div class="bingo-actions">' +
          '<button type="button" class="btn btn-primary btn-sm" id="bingoPickOk">このマスに入れる</button>' +
          '<button type="button" class="btn btn-secondary btn-sm" id="bingoPickCancel">閉じる</button>' +
        '</div>' +
      '</div>'
    );
  }

  async function initMyPageBingo() {
    const root = document.getElementById('mypageBingoRoot');
    if (!root) return;
    const user = currentUser();
    if (!user) {
      root.innerHTML = '<div class="info-box"><p>ログインすると個人ビンゴを作れます。</p></div>';
      return;
    }
    root.innerHTML = '<p class="text-muted">読み込み中…</p>';
    try {
      const master = await loadSongMaster();
      const board = await currentBoard();
      if (!board) {
        root.innerHTML = '<div class="info-box"><p>個人ビンゴは毎月30日から作れます。次の公開までお待ちください。</p></div>';
        return;
      }
      const pool = songsForCutoff(master, board.cutoffAt || board.eventStart);
      const masterById = {};
      (master.songs || []).forEach((s) => { masterById[s.id] = s; });
      let card = await loadPersonal(board.id);
      if (!card || !Array.isArray(card.cells) || card.cells.length !== 25) {
        card = { bingoId: board.id, cells: emptyPersonalCells(), filled: {}, reflected: [], created: false };
      }
      if (!card.filled) card.filled = {};
      if (!Array.isArray(card.reflected)) card.reflected = [];
      let fills = await loadFills(board.id);

      const paint = () => {
        const created = !!card.created;
        root.innerHTML =
          '<div class="info-box mb-2"><p><strong>' + esc(board.eventName || board.title) + '</strong> の個人ビンゴです。中央は FREE。' +
            (created
              ? '確定後は、遊んだ曲をタップすると確認のあとプレイ済みになります。'
              : '好きな曲をマスに当てはめるか、ランダムで並べてから「これで確定」を押してください。') +
          '</p></div>' +
          '<p class="bingo-meta__stat">個人ビンゴ <strong>' + personalLines(card, fills) + '</strong></p>' +
          renderPersonalGrid(card, masterById, fills, created) +
          (created ? '' : pickerHtml(pool, '')) +
          '<div class="bingo-actions">' +
            (created
              ? '<button type="button" class="btn btn-secondary" id="bingoEditBtn">作り直す</button>' +
                '<button type="button" class="btn btn-primary" id="bingoExportBtn">画像を保存</button>'
              : '<button type="button" class="btn btn-secondary" id="bingoManualBtn">自分で作る</button>' +
                '<button type="button" class="btn btn-secondary" id="bingoRandomBtn">ランダムで作る</button>' +
                '<button type="button" class="btn btn-primary" id="bingoSaveBtn">これで確定</button>') +
            '<a href="#/bingo" class="btn btn-secondary" data-link>ホームの共同ビンゴを見る</a>' +
          '</div>' +
          '<p class="form-hint">' +
            (created
              ? 'プレイ済みのマスには「プレイ済み」と出ます。共同ビンゴにある曲は、最初に埋めた人の名前も表示します。画像を保存すると、このビンゴを1枚の画像として出せます。'
              : '空きマスを押して楽曲リストから好きな曲を選べます。同じ曲は1枚に1回だけ置けます。') +
          '</p>' +
          reflectedHtml(card) +
          '<p class="form-error" id="bingoError" hidden></p>';

        let pickIndex = -1;
        const picker = root.querySelector('#bingoPicker');
        const select = root.querySelector('#bingoSongSelect');
        const search = root.querySelector('#bingoSongSearch');

        function showError(msg) {
          const el = root.querySelector('#bingoError');
          if (!el) return;
          el.hidden = !msg;
          el.textContent = msg || '';
        }

        function fillRandomCells() {
          const ids = pool.map((s) => s.id);
          for (let i = ids.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            const t = ids[i]; ids[i] = ids[j]; ids[j] = t;
          }
          const next = emptyPersonalCells();
          let p = 0;
          for (let i = 0; i < next.length; i++) {
            if (next[i] === FREE) continue;
            next[i] = ids[p++];
          }
          return next;
        }

        let confirmingPlay = false;
        root.querySelectorAll('.bingo5-cell[data-idx]').forEach((btn) => {
          btn.addEventListener('click', async () => {
            const idx = parseInt(btn.getAttribute('data-idx'), 10);
            if (card.created) {
              const songId = card.cells[idx];
              if (!songId || songId === FREE || confirmingPlay) return;
              const song = masterById[songId] || {};
              confirmingPlay = true;
              const ok = await askPlayConfirm(song.name || '');
              confirmingPlay = false;
              if (!ok) return;
              if (!card.filled) card.filled = {};
              card.filled[String(songId)] = true;
              try {
                await savePersonal(board.id, card);
              } catch (e) {
                delete card.filled[String(songId)];
                showError(e.message || String(e));
                return;
              }
              try {
                const claim = await claimFill(board, songId);
                fills = await loadFills(board.id);
                if (claim && claim.claimed) {
                  const already = card.reflected.some((item) => Number(item.songId) === Number(songId));
                  if (!already) {
                    card.reflected.push({
                      songId: Number(songId),
                      name: song.name || '',
                      at: (claim.fill && claim.fill.filledAt) || new Date().toISOString(),
                      timeText: formatFillTime((claim.fill && claim.fill.filledAt) || new Date().toISOString()),
                    });
                    await savePersonal(board.id, card);
                  }
                }
              } catch (e) {
                console.warn('[bingo] 共同ビンゴ反映後の保存に失敗:', e);
              }
              paint();
              return;
            }
            pickIndex = idx;
            if (picker) picker.hidden = false;
            if (select) select.value = card.cells[idx] && card.cells[idx] !== FREE ? String(card.cells[idx]) : '';
          });
        });

        if (search) {
          search.addEventListener('input', () => {
            const q = search.value.trim().toLowerCase();
            Array.from(select.options).forEach((opt, i) => {
              if (i === 0) return;
              opt.hidden = q && opt.textContent.toLowerCase().indexOf(q) < 0;
            });
          });
        }
        const ok = root.querySelector('#bingoPickOk');
        if (ok) {
          ok.addEventListener('click', () => {
            const val = parseInt(select.value, 10);
            if (!val || pickIndex < 0) return;
            const used = card.cells.some((id, i) => i !== pickIndex && Number(id) === val);
            if (used) {
              showError('同じ曲は1枚のビンゴに1回だけ置けます。');
              return;
            }
            card.cells[pickIndex] = val;
            picker.hidden = true;
            paint();
          });
        }
        const cancel = root.querySelector('#bingoPickCancel');
        if (cancel) cancel.addEventListener('click', () => { picker.hidden = true; });

        const manualBtn = root.querySelector('#bingoManualBtn');
        if (manualBtn) {
          manualBtn.addEventListener('click', () => {
            card = { bingoId: board.id, cells: emptyPersonalCells(), filled: {}, reflected: [], created: false };
            paint();
          });
        }

        const randomBtn = root.querySelector('#bingoRandomBtn');
        if (randomBtn) {
          randomBtn.addEventListener('click', () => {
            card = { bingoId: board.id, cells: fillRandomCells(), filled: {}, reflected: [], created: false };
            paint();
          });
        }

        const saveBtn = root.querySelector('#bingoSaveBtn');
        if (saveBtn) {
          saveBtn.addEventListener('click', async () => {
            const missing = card.cells.some((id) => !id);
            if (missing) {
              showError('空きマスがあります。すべて選ぶか、ランダムで作ってください。');
              return;
            }
            card.created = true;
            try {
              await savePersonal(board.id, card);
              paint();
            } catch (e) {
              showError(e.message || String(e));
            }
          });
        }

        const editBtn = root.querySelector('#bingoEditBtn');
        if (editBtn) {
          editBtn.addEventListener('click', () => {
            card.created = false;
            card.filled = {};
            paint();
          });
        }

        const exportBtn = root.querySelector('#bingoExportBtn');
        if (exportBtn) {
          exportBtn.addEventListener('click', async () => {
            exportBtn.disabled = true;
            exportBtn.textContent = '画像を作成中…';
            try {
              await exportPersonalBingoImage(card, masterById, fills, board, user);
            } catch (e) {
              showError(e.message || String(e));
            }
            exportBtn.disabled = false;
            exportBtn.textContent = '画像を保存';
          });
        }
      };

      paint();
      watchFills(board.id, (nextFills) => {
        fills = nextFills || {};
        if (card.created) paint();
      });
    } catch (e) {
      console.error(e);
      root.innerHTML = '<div class="info-box"><p>個人ビンゴを読み込めませんでした。</p></div>';
    }
  }

  async function mypageSummary() {
    try {
      const board = await currentBoard();
      if (!board) return '毎月30日に個人ビンゴを作れます';
      const card = await loadPersonal(board.id);
      if (!card || !card.created) return '5×5の個人ビンゴを作成できます';
      return '作成済み ・ ビンゴ ' + personalLines(card, {});
    } catch (e) {
      return 'チアフルビンゴの個人カード';
    }
  }

  return {
    initHome,
    initBoardPage,
    initPastList,
    initPastBoard,
    initMyPageBingo,
    mypageSummary,
    stopWatch,
  };
})();

window.MiraiCheerfulBingo = MiraiCheerfulBingo;
