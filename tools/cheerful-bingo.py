#!/usr/bin/env python3
"""チアフルビンゴ用の楽曲マスタ更新と 25x25 ビンゴ生成。

使い方:
  python3 tools/cheerful-bingo.py update-songs
  python3 tools/cheerful-bingo.py generate
  python3 tools/cheerful-bingo.py generate --force
  python3 tools/cheerful-bingo.py sync-firebase

毎月29日 00:00 JST に update-songs、毎月30日 00:00 JST に generate する想定。
2月は30日がないので、末日 00:00 JST に generate する。
チアフルカーニバル開催中で当期ビンゴが無い場合も generate が盤面を作る。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (compatible; MiraiKissa/1.0; +https://39cafe.fictionscale.jp/)"
MASTER_BASE = "https://sekai-world.github.io/sekai-master-db-diff"
JACKET_BASE = "https://storage.sekai.best/sekai-jp-assets/music/jacket"
KISO_JSON = ROOT / "data" / "楽曲基礎点.json"
SONG_MASTER = ROOT / "data" / "song-master.json"
SONG_MASTER_JS = ROOT / "js" / "song-master-data.js"
JACKET_DIR = ROOT / "img" / "jackets"
BINGO_DIR = ROOT / "data" / "cheerful-bingos"
BINGO_INDEX = BINGO_DIR / "index.json"
BINGO_JS = ROOT / "js" / "cheerful-bingo-data.js"
EXCLUDE_TITLE_RE = re.compile(r"メドレー")

FIREBASE_PROJECT = "cafe-9d3b7"
FIREBASE_BUCKET = "cafe-9d3b7.firebasestorage.app"


def now_jst() -> datetime:
    return datetime.now(JST)


def http_get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.read()


def http_json(url: str):
    return json.loads(http_get(url).decode("utf-8"))


def norm_title(name: str) -> str:
    s = unicodedata.normalize("NFKC", str(name or "")).lower()
    s = s.replace("∞", "infinity")
    s = s.replace("’", "'").replace("‘", "'").replace("`", "'")
    s = re.sub(r"[\s\u3000]+", "", s)
    s = re.sub(r"[!！?？&＆・･〜~☆★◎◯○●\[\]【】()（）「」『』、。,.・:：;；/／\\\-ー−_+=＋*＊'\"“”]", "", s)
    return s


def load_kiso_songs():
    if not KISO_JSON.exists():
        return []
    data = json.loads(KISO_JSON.read_text(encoding="utf-8"))
    return list(data.get("songs") or [])


def last_day(year: int, month: int) -> int:
    if month == 12:
        nxt = datetime(year + 1, 1, 1, tzinfo=JST)
    else:
        nxt = datetime(year, month + 1, 1, tzinfo=JST)
    return (nxt - timedelta(days=1)).day


def bingo_day(year: int, month: int) -> int:
    return min(30, last_day(year, month))


def period_start_for(dt: datetime) -> datetime:
    day = bingo_day(dt.year, dt.month)
    start = datetime(dt.year, dt.month, day, 0, 0, 0, tzinfo=JST)
    if dt >= start:
        return start
    prev_month = dt.month - 1 or 12
    prev_year = dt.year if dt.month > 1 else dt.year - 1
    prev_day = bingo_day(prev_year, prev_month)
    return datetime(prev_year, prev_month, prev_day, 0, 0, 0, tzinfo=JST)


def next_period_start(start: datetime) -> datetime:
    month = start.month + 1
    year = start.year
    if month == 13:
        month = 1
        year += 1
    return datetime(year, month, bingo_day(year, month), 0, 0, 0, tzinfo=JST)


def ms_to_jst(ms) -> datetime | None:
    try:
        n = int(ms)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return datetime.fromtimestamp(n / 1000, JST)


def fetch_events():
    return http_json(MASTER_BASE + "/events.json")


def cheerful_events(events):
    out = []
    for e in events or []:
        if str(e.get("eventType") or "") != "cheerful_carnival":
            continue
        name = str(e.get("name") or "")
        if "テスト" in name:
            continue
        out.append(e)
    return out


def pick_event_for_period(events, start: datetime, end: datetime, now: datetime):
    chosen = None
    for e in cheerful_events(events):
        st = ms_to_jst(e.get("startAt"))
        closed = ms_to_jst(e.get("closedAt") or e.get("aggregateAt"))
        if not st:
            continue
        # 当期（30日〜翌29日）に開始、または開催中の本番チアフル
        in_period = start <= st < end
        ongoing = st <= now and (closed is None or now <= closed + timedelta(days=1))
        if in_period or ongoing:
            if chosen is None or st > ms_to_jst(chosen.get("startAt")):
                chosen = e
    return chosen


def resize_jacket(raw: bytes, dest: Path) -> None:
    from PIL import Image

    im = Image.open(BytesIO(raw)).convert("RGB")
    im.thumbnail((128, 128))
    dest.parent.mkdir(parents=True, exist_ok=True)
    im.save(dest, format="WEBP", quality=78, method=4)


def download_jacket(asset: str, dest: Path) -> bool:
    if dest.exists() and dest.stat().st_size > 0:
        return True
    url = f"{JACKET_BASE}/{asset}/{asset}.webp"
    try:
        raw = http_get(url, timeout=40)
        resize_jacket(raw, dest)
        return True
    except Exception as e:
        png_url = f"{JACKET_BASE}/{asset}/{asset}.png"
        try:
            raw = http_get(png_url, timeout=40)
            resize_jacket(raw, dest)
            return True
        except Exception:
            print(f"jacket fail {asset}: {e}", file=sys.stderr)
            return False


def write_placeholder_jacket(dest: Path, label: str) -> None:
    from PIL import Image, ImageDraw

    dest.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", (128, 128), (16, 185, 129))
    draw = ImageDraw.Draw(im)
    text = (label or "?")[:8]
    draw.rectangle((8, 8, 120, 120), outline=(255, 255, 255), width=3)
    draw.text((16, 54), text, fill=(255, 255, 255))
    im.save(dest, format="WEBP", quality=78, method=4)


def build_song_master(download_jackets: bool = True) -> dict:
    print("楽曲マスタを取得しています…")
    musics = http_json(MASTER_BASE + "/musics.json")
    diffs = http_json(MASTER_BASE + "/musicDifficulties.json")
    limited_rows = http_json(MASTER_BASE + "/limitedTimeMusics.json")
    kiso_songs = load_kiso_songs()

    kiso_by_norm = {}
    for s in kiso_songs:
        key = norm_title(s.get("name"))
        if key and key not in kiso_by_norm:
            kiso_by_norm[key] = s

    levels = {}
    for d in diffs:
        mid = d.get("musicId")
        diff = str(d.get("musicDifficulty") or "")
        if mid is None or not diff:
            continue
        levels.setdefault(mid, {})[diff] = {
            "playLevel": d.get("playLevel"),
            "plus": bool(d.get("isPlus")),
            "notes": d.get("totalNoteCount"),
        }

    limited_ids = set()
    for row in limited_rows or []:
        try:
            limited_ids.add(int(row.get("musicId")))
        except (TypeError, ValueError):
            continue

    prev_missing = set()
    if SONG_MASTER.exists():
        try:
            prev = json.loads(SONG_MASTER.read_text(encoding="utf-8"))
            prev_missing = {
                int(s["id"])
                for s in (prev.get("songs") or [])
                if s.get("jacketMissing") and s.get("id") is not None
            }
        except (OSError, ValueError, TypeError, KeyError):
            prev_missing = set()

    songs = []
    jackets_needed = []
    for m in musics:
        title = str(m.get("title") or "").strip()
        if not title or EXCLUDE_TITLE_RE.search(title):
            continue
        mid = int(m["id"])
        asset = str(m.get("assetbundleName") or f"jacket_s_{mid:03d}")
        published = int(m.get("publishedAt") or 0)
        kiso = kiso_by_norm.get(norm_title(title))
        # 期間限定曲は除外。あとから通常実装された曲（基礎点あり）は残す。
        is_limited = mid in limited_ids and not kiso
        jacket_rel = f"img/jackets/{mid}.webp"
        song = {
            "id": mid,
            "name": title,
            "kisoName": (kiso or {}).get("name") or "",
            "kiso": (kiso or {}).get("kiso"),
            "unit": (kiso or {}).get("unit") or "",
            "publishedAt": published,
            "assetbundleName": asset,
            "jacket": jacket_rel,
            "jacketStorage": f"songs/jackets/{mid}.webp",
            "difficulties": levels.get(mid) or {},
            "limited": is_limited,
        }
        song["jacketMissing"] = False
        songs.append(song)
        jackets_needed.append((asset, JACKET_DIR / f"{mid}.webp"))

    songs.sort(key=lambda s: (s["publishedAt"], s["id"]))

    if download_jackets:
        JACKET_DIR.mkdir(parents=True, exist_ok=True)
        print(f"ジャケットを保存します（{len(jackets_needed)}件）…")
        ok = 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {pool.submit(download_jacket, asset, dest): dest for asset, dest in jackets_needed}
            for fut in as_completed(futs):
                if fut.result():
                    ok += 1
        print(f"ジャケット保存: {ok}/{len(jackets_needed)}")
        for song in songs:
            dest = JACKET_DIR / f"{song['id']}.webp"
            if not dest.exists() or dest.stat().st_size == 0:
                write_placeholder_jacket(dest, song["name"])
                song["jacketMissing"] = True
                print(f"placeholder jacket: {song['id']} {song['name']}")
    else:
        for song in songs:
            dest = JACKET_DIR / f"{song['id']}.webp"
            if song["id"] in prev_missing or not dest.exists() or dest.stat().st_size == 0:
                song["jacketMissing"] = True

    limited_song_ids = [s["id"] for s in songs if s.get("limited")]
    payload = {
        "version": 1,
        "updatedAt": now_jst().isoformat(),
        "source": MASTER_BASE,
        "songCount": len(songs),
        "limitedSongIds": limited_song_ids,
        "songs": songs,
    }
    SONG_MASTER.parent.mkdir(parents=True, exist_ok=True)
    SONG_MASTER.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_song_master_js(payload)
    print(f"書き出し: {SONG_MASTER} ({len(songs)}曲)")
    return payload


def write_song_master_js(payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    SONG_MASTER_JS.write_text(
        "/* generated by tools/cheerful-bingo.py */\n"
        "window.MIRAI_SONG_MASTER = " + body + ";\n",
        encoding="utf-8",
    )


def load_song_master() -> dict:
    if not SONG_MASTER.exists():
        raise SystemExit("data/song-master.json がありません。先に update-songs を実行してください。")
    return json.loads(SONG_MASTER.read_text(encoding="utf-8"))


def hash_seed(text: str) -> int:
    h = 2166136261
    for ch in text:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def mulberry32(seed: int):
    state = seed & 0xFFFFFFFF

    def rand():
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = state
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        t &= 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296

    return rand


def shuffle_copy(items, seed_text: str):
    arr = list(items)
    rand = mulberry32(hash_seed(seed_text))
    for i in range(len(arr) - 1, 0, -1):
        j = int(rand() * (i + 1))
        arr[i], arr[j] = arr[j], arr[i]
    return arr


def songs_published_by(master: dict, cutoff_ms: int):
    songs = []
    for s in master.get("songs") or []:
        pub = int(s.get("publishedAt") or 0)
        if pub and pub <= cutoff_ms and not s.get("jacketMissing") and not s.get("limited"):
            songs.append(s)
    return songs


def replace_unavailable_cells(board: dict, pool: list) -> bool:
    pool_by_id = {int(s["id"]): s for s in pool}
    used = {int(c["id"]) for c in (board.get("cells") or []) if int(c.get("id") or 0) in pool_by_id}
    unused = [s for s in pool if int(s["id"]) not in used]
    unused = shuffle_copy(unused, str(board.get("id") or "") + ":replace")
    changed = False
    ui = 0
    for cell in board.get("cells") or []:
        cid = int(cell.get("id") or 0)
        if cid in pool_by_id:
            continue
        if ui >= len(unused):
            raise SystemExit("盤面の差し替え曲が足りません")
        s = unused[ui]
        ui += 1
        cell["id"] = s["id"]
        cell["name"] = s["name"]
        cell["jacket"] = s.get("jacket") or f"img/jackets/{s['id']}.webp"
        cell["kiso"] = s.get("kiso")
        used.add(int(s["id"]))
        changed = True
    if board.get("songCount") != len(pool):
        board["songCount"] = len(pool)
        changed = True
    return changed


def load_bingo_index() -> dict:
    if BINGO_INDEX.exists():
        return json.loads(BINGO_INDEX.read_text(encoding="utf-8"))
    return {"currentId": "", "bingos": []}


def write_bingo_js(index: dict) -> None:
    boards = {}
    for item in index.get("bingos") or []:
        bid = item.get("id")
        path = BINGO_DIR / f"{bid}.json"
        if bid and path.exists():
            boards[bid] = json.loads(path.read_text(encoding="utf-8"))
    payload = {"index": index, "boards": boards}
    BINGO_JS.write_text(
        "/* generated by tools/cheerful-bingo.py */\n"
        "window.MIRAI_CHEERFUL_BINGO_DATA = "
        + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        + ";\n",
        encoding="utf-8",
    )


def generate_bingo(force: bool = False, at: datetime | None = None) -> dict | None:
    now = at or now_jst()
    master = load_song_master()
    events = fetch_events()
    start = period_start_for(now)
    end = next_period_start(start)
    event = pick_event_for_period(events, start, end, now)

    if now < start and not event:
        print(f"まだ生成時刻前です（次は {start.isoformat()}）")
        return None

    if event:
        bingo_id = f"event-{event['id']}"
        title = str(event.get("name") or "チアフルカーニバル")
        cutoff_dt = ms_to_jst(event.get("startAt")) or now
        event_id = event.get("id")
        event_name = title
        event_start = cutoff_dt.isoformat()
        event_end_dt = ms_to_jst(event.get("aggregateAt") or event.get("closedAt"))
        event_end = event_end_dt.isoformat() if event_end_dt else ""
    else:
        bingo_id = f"month-{start.strftime('%Y-%m')}"
        title = f"{start.year}年{start.month}月のチアフルビンゴ"
        cutoff_dt = now if now < end else end - timedelta(seconds=1)
        event_id = None
        event_name = ""
        event_start = start.isoformat()
        event_end = end.isoformat()

    # 開催日までに実装されている楽曲
    cutoff_ms = int(cutoff_dt.timestamp() * 1000)
    pool = songs_published_by(master, cutoff_ms)
    if len(pool) < 625:
        raise SystemExit(f"ビンゴに必要な625曲が足りません（{len(pool)}曲）")

    out_path = BINGO_DIR / f"{bingo_id}.json"
    index = load_bingo_index()
    if out_path.exists() and not force and index.get("currentId") == bingo_id:
        board = json.loads(out_path.read_text(encoding="utf-8"))
        if replace_unavailable_cells(board, pool):
            out_path.write_text(json.dumps(board, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"既存ビンゴから対象外の曲を差し替えました: {bingo_id}")
        else:
            print(f"既存のビンゴを維持します: {bingo_id}")
        write_bingo_js(index)
        return board

    picked = shuffle_copy(pool, bingo_id)[:625]
    cells = []
    for i, s in enumerate(picked):
        cells.append({
            "i": i,
            "id": s["id"],
            "name": s["name"],
            "jacket": s.get("jacket") or f"img/jackets/{s['id']}.webp",
            "kiso": s.get("kiso"),
        })

    board = {
        "id": bingo_id,
        "size": 25,
        "title": title,
        "eventId": event_id,
        "eventName": event_name,
        "eventStart": event_start,
        "eventEnd": event_end,
        "periodStart": start.isoformat(),
        "periodEnd": end.isoformat(),
        "cutoffAt": cutoff_dt.isoformat(),
        "generatedAt": now.isoformat(),
        "songCount": len(pool),
        "cells": cells,
    }
    BINGO_DIR.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(board, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    items = [b for b in (index.get("bingos") or []) if b.get("id") != bingo_id]
    items.insert(0, {
        "id": bingo_id,
        "title": title,
        "eventName": event_name,
        "periodStart": start.isoformat(),
        "generatedAt": now.isoformat(),
    })
    index = {"currentId": bingo_id, "bingos": items}
    BINGO_INDEX.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_bingo_js(index)
    print(f"ビンゴを生成しました: {bingo_id} / {title} / 候補{len(pool)}曲")
    return board


def _b64url(data: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def firebase_access_token(sa: dict) -> str:
    """サービスアカウント JSON から Google OAuth アクセストークンを取る。"""
    now = int(time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claim = _b64url(json.dumps({
        "iss": sa["client_email"],
        "scope": "https://www.googleapis.com/auth/datastore https://www.googleapis.com/auth/devstorage.full_control",
        "aud": "https://oauth2.googleapis.com/token",
        "iat": now,
        "exp": now + 3600,
    }).encode())
    signing_input = f"{header}.{claim}".encode()
    key_path = ROOT / ".firebase-sa-key.pem"
    try:
        key_path.write_text(sa["private_key"], encoding="utf-8")
        import subprocess
        sig = subprocess.check_output(
            ["openssl", "dgst", "-sha256", "-sign", str(key_path)],
            input=signing_input,
        )
    finally:
        if key_path.exists():
            key_path.unlink()
    jwt = f"{header}.{claim}.{_b64url(sig)}"
    body = urllib.parse.urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": jwt,
    }).encode()
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=30) as res:
        tok = json.loads(res.read().decode())
    return tok["access_token"]


def firestore_set(token: str, doc_path: str, fields: dict) -> None:
    url = (
        f"https://firestore.googleapis.com/v1/projects/{FIREBASE_PROJECT}"
        f"/databases/(default)/documents/{doc_path}"
    )
    req = urllib.request.Request(
        url,
        data=json.dumps({"fields": fields}).encode(),
        method="PATCH",
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as res:
        res.read()


def py_to_fs(value):
    if value is None:
        return {"nullValue": None}
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int) and not isinstance(value, bool):
        return {"integerValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, str):
        return {"stringValue": value}
    if isinstance(value, list):
        return {"arrayValue": {"values": [py_to_fs(v) for v in value]}}
    if isinstance(value, dict):
        return {"mapValue": {"fields": {k: py_to_fs(v) for k, v in value.items()}}}
    return {"stringValue": str(value)}


def storage_upload(token: str, local: Path, dest: str) -> str:
    from urllib.parse import quote
    url = (
        f"https://storage.googleapis.com/upload/storage/v1/b/{FIREBASE_BUCKET}/o"
        f"?uploadType=media&name={quote(dest, safe='')}"
    )
    data = local.read_bytes()
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "image/webp",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as res:
        res.read()
    return f"https://firebasestorage.googleapis.com/v0/b/{FIREBASE_BUCKET}/o/{quote(dest, safe='')}?alt=media"


def load_service_account():
    raw = os.environ.get("FIREBASE_SERVICE_ACCOUNT_JSON") or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if not raw:
        return None
    path = Path(raw)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def sync_firebase() -> None:
    sa = load_service_account()
    if not sa:
        print("FIREBASE_SERVICE_ACCOUNT_JSON が無いので Firebase 同期をスキップします。")
        print("ローカルの data/song-master.json と img/jackets/ は更新済みです。")
        return
    master = load_song_master()
    token = firebase_access_token(sa)
    print("ジャケットを Firebase Storage へ上げます…")
    uploaded = 0
    for song in master.get("songs") or []:
        local = ROOT / song["jacket"]
        if not local.exists():
            continue
        try:
            url = storage_upload(token, local, song["jacketStorage"])
            song["jacketUrl"] = url
            uploaded += 1
        except Exception as e:
            print(f"storage fail {song['id']}: {e}", file=sys.stderr)
    print(f"Storage 保存: {uploaded}件")

    # Firestore は 1 ドキュメント 1MiB 制限があるので、楽曲は 80 件ずつ分割する
    songs = master.get("songs") or []
    chunk_size = 80
    chunks = [songs[i:i + chunk_size] for i in range(0, len(songs), chunk_size)]
    firestore_set(token, "gameData/songMaster", {
        "updatedAt": py_to_fs(master.get("updatedAt")),
        "songCount": py_to_fs(len(songs)),
        "chunkCount": py_to_fs(len(chunks)),
        "source": py_to_fs(master.get("source")),
    })
    for i, chunk in enumerate(chunks):
        firestore_set(token, f"gameData/songMaster/chunks/{i}", {
            "index": py_to_fs(i),
            "songs": py_to_fs(chunk),
        })
        print(f"Firestore chunk {i + 1}/{len(chunks)}")

    index = load_bingo_index()
    current_id = index.get("currentId")
    if current_id:
        board = json.loads((BINGO_DIR / f"{current_id}.json").read_text(encoding="utf-8"))
        firestore_set(token, f"cheerfulBingos/{current_id}", {
            "id": py_to_fs(board["id"]),
            "size": py_to_fs(board["size"]),
            "title": py_to_fs(board["title"]),
            "eventId": py_to_fs(board.get("eventId")),
            "eventName": py_to_fs(board.get("eventName") or ""),
            "eventStart": py_to_fs(board.get("eventStart") or ""),
            "eventEnd": py_to_fs(board.get("eventEnd") or ""),
            "periodStart": py_to_fs(board.get("periodStart") or ""),
            "periodEnd": py_to_fs(board.get("periodEnd") or ""),
            "cutoffAt": py_to_fs(board.get("cutoffAt") or ""),
            "generatedAt": py_to_fs(board.get("generatedAt") or ""),
            "songCount": py_to_fs(board.get("songCount") or 0),
            "cells": py_to_fs(board.get("cells") or []),
        })
        firestore_set(token, "cheerfulBingos/current", {
            "currentId": py_to_fs(current_id),
            "updatedAt": py_to_fs(now_jst().isoformat()),
        })
        print(f"Firestore にビンゴ {current_id} を保存しました")
    SONG_MASTER.write_text(json.dumps(master, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_song_master_js(master)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["update-songs", "generate", "sync-firebase", "all"])
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--skip-jackets", action="store_true")
    parser.add_argument("--if-due", action="store_true", help="更新日・生成日以外は何もしない")
    args = parser.parse_args()

    now = now_jst()
    if args.if_due and args.command in ("update-songs", "all"):
        last = last_day(now.year, now.month)
        due = now.day == 29 or (now.month == 2 and now.day == last)
        if not due:
            print(f"楽曲更新日ではないのでスキップします（{now.date()}）")
            if args.command == "update-songs":
                return
        else:
            build_song_master(download_jackets=not args.skip_jackets)
    elif args.command in ("update-songs", "all"):
        build_song_master(download_jackets=not args.skip_jackets)

    if args.command in ("generate", "all"):
        generate_bingo(force=args.force)
    if args.command in ("sync-firebase", "all"):
        sync_firebase()


if __name__ == "__main__":
    import urllib.parse  # noqa: E402  used by firebase helpers
    main()
