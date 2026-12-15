#!/usr/bin/env python3
"""jp.seka.ing の過去イベント終値ボーダーを取り込み、
js/border-rankings-data.js と data/border-rankings.json を再生成する。

取得元:
  https://jp.seka.ing/api/events
  https://jp.seka.ing/api/events/{id}/leaderboard
  （画面: https://jp.seka.ing/events/{id} ）

seka.ing がスナップショットを持つ終了イベント（おおよそ #187 以降）は
T10/T50/T100/T200/T500/T1000/T2000/T5000 を上書きする。
それより前のイベントは既存データを残す。開催中の回は取り込まない。

Cloudflare で API が 403 のときは Playwright でサイトを開くか、
data/sekaing-finals.json を使う。

バナー（Cover Character）は https://pjsk.moe/ja-jp/events/{id}/ と同じ
metadata.pjsk.moe の eventStories.bannerGameCharacterUnitId。

使い方:
  python3 tools/import-border-sekaing.py
  python3 tools/import-border-sekaing.py --auto
  python3 tools/import-border-sekaing.py --browser
  python3 tools/import-border-sekaing.py --from-file data/sekaing-finals.json

--auto は終了直後のイベントが無ければ何もしない（GitHub Actions 用）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import time
import unicodedata
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_JS = ROOT / "js" / "border-rankings-data.js"
OUT_JSON = ROOT / "data" / "border-rankings.json"
CACHE = ROOT / "data" / "sekaing-finals.json"
BANNER_CACHE = ROOT / "data" / "event-banners.json"
BASE = "https://jp.seka.ing"
MASTER_BASE = "https://raw.githubusercontent.com/Sekai-World/sekai-master-db-diff/main"
MASTER_EVENTS_URL = f"{MASTER_BASE}/events.json"
# バナー（Cover Character）は pjsk.moe と同じマスター
PJSK_MOE_MASTER = "https://metadata.pjsk.moe/jp/master"
PJSK_MOE_EVENT = "https://pjsk.moe/ja-jp/events/{id}/"

VS_UNIT_PREFIX = {
    "light_sound": "レオニ",
    "idol": "モモジャン",
    "street": "ビビ",
    "theme_park": "ダショ",
    "school_refusal": "ニーゴ",
}
# 集計直後はスナップショットが途中のことがある
GRACE = timedelta(minutes=15)
# 終了後しばらくは終値として再取得する
RECENT = timedelta(hours=36)
# seka.ing がスナップショットを持ち始めたイベント
SEKAING_SINCE_ID = 187

TIERS = ["10", "50", "100", "200", "500", "1000", "2000", "5000"]
ROW_KEYS = ["eventName", "pointsDisplay", "eventType", "banner", "unit", "days", "bonus", "points"]
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

UNIT_MAP = {
    "light_sound": "レオニ",
    "idol": "モモジャン",
    "street": "ビビバス",
    "theme_park": "ワンダショ",
    "school_refusal": "ニーゴ",
    "piapro": "混合",
    "none": "混合",
}

NAME_ALIASES = {
    "aweakeningbeat": "awakeningbeat",
    "parallelharmonious": "parallelharmonies",
}

TYPE_LABEL = {
    "marathon": "マラソン",
    "cheerful_carnival": "チアフル",
    "world_bloom": "ワールドリンク",
}


def points_display(n: int) -> str:
    n = int(round(n))
    oku = n // 100_000_000
    man = (n % 100_000_000) // 10_000
    if oku > 0:
        return f"約{oku}億{man}万P" if man else f"約{oku}億P"
    if man > 0:
        return f"約{man}万P"
    return f"約{n}P"


def load_existing_js() -> dict | None:
    if not OUT_JS.exists():
        return None
    text = OUT_JS.read_text(encoding="utf-8")
    m = re.search(r"const EMBEDDED_BORDER_DATA\s*=\s*(\{.*\});?\s*$", text, re.S)
    if not m:
        return None
    return json.loads(m.group(1))


def http_get_json(url: str) -> dict | list:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            raw = res.read().decode("utf-8")
    except Exception:
        raw = subprocess.check_output(["curl", "-sL", "-A", UA, url], timeout=30).decode("utf-8")
    if raw.lstrip().startswith("<"):
        raise RuntimeError(f"HTML が返った（Cloudflare 等）: {url}")
    return json.loads(raw)


def extract_finals(payload: dict) -> dict[str, int]:
    points: dict[str, int] = {}
    want = set(TIERS)
    for row in list(payload.get("rankings") or []) + list(payload.get("borders") or []):
        rank = str(row.get("rank") or "")
        score = row.get("score")
        if rank in want and isinstance(score, (int, float)) and score > 0:
            points[rank] = int(score)
    return points


def parse_iso(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def is_test_name(name: str) -> bool:
    return "テストイベント" in (name or "")


def load_cache(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def cache_by_id(cache: dict | None) -> dict:
    out = {}
    for ev in (cache or {}).get("events") or []:
        eid = ev.get("id")
        if eid is not None:
            out[eid] = ev
    return out


def event_row(ev: dict, finals: dict[str, int]) -> dict:
    return {
        "id": ev.get("id"),
        "name": str(ev.get("name") or ""),
        "name_key": ev.get("name_key"),
        "type": ev.get("type"),
        "unit": ev.get("unit"),
        "starts_at": ev.get("starts_at"),
        "ends_at": ev.get("ends_at"),
        "finals": finals,
    }


def should_refresh(ev: dict, cached: dict | None, now: datetime) -> bool:
    end_dt = parse_iso(ev.get("ends_at"))
    if end_dt is None or end_dt >= now:
        return False
    if now - end_dt < GRACE:
        return False
    if not cached or not (cached.get("finals") or {}):
        return True
    if now - end_dt <= RECENT:
        return True
    have = {str(k) for k in (cached.get("finals") or {})}
    return not set(TIERS).issubset(have)


def collect_finals(events_meta: list, get_leaderboard, now: datetime, cache: dict | None) -> dict:
    if not isinstance(events_meta, list):
        raise RuntimeError("/api/events の形が想定と違います")
    cached = cache_by_id(cache)
    used: set = set()
    out: list[dict] = []
    fetched = 0

    for ev in events_meta:
        name = str(ev.get("name") or "")
        if is_test_name(name):
            continue
        end_dt = parse_iso(ev.get("ends_at"))
        if end_dt is None or end_dt >= now:
            continue
        if now - end_dt < GRACE:
            continue
        if not ev.get("has_snapshot"):
            old = cached.get(ev.get("id"))
            if old and old.get("finals"):
                out.append(old)
                used.add(ev.get("id"))
            continue

        eid = ev.get("id")
        old = cached.get(eid)
        if not should_refresh(ev, old, now) and old and old.get("finals"):
            out.append(old)
            used.add(eid)
            continue

        lb = get_leaderboard(eid)
        finals = extract_finals(lb if isinstance(lb, dict) else {})
        if not finals and old and old.get("finals"):
            out.append(old)
            used.add(eid)
            continue
        if not finals:
            continue
        fetched += 1
        out.append(event_row(ev, finals))
        used.add(eid)
        time.sleep(0.15)

    for eid, old in cached.items():
        if eid in used:
            continue
        if old.get("finals"):
            out.append(old)

    out.sort(key=lambda row: (row.get("id") is None, row.get("id") or 0))
    data = {
        "source": BASE,
        "fetchedAt": now.isoformat(),
        "refreshed": fetched,
        "events": out,
    }
    CACHE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return data


def http_leaderboard(eid) -> dict:
    return http_get_json(f"{BASE}/api/events/{eid}/leaderboard")


def fetch_from_site(cache: dict | None = None) -> dict:
    now = datetime.now(timezone.utc)
    events_meta = http_get_json(f"{BASE}/api/events")
    return collect_finals(events_meta, http_leaderboard, now, cache)


def fetch_from_browser(cache: dict | None = None) -> dict:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as err:
        raise RuntimeError(
            "Playwright がありません。pip install playwright && playwright install chromium"
        ) from err

    now = datetime.now(timezone.utc)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(user_agent=UA, locale="ja-JP")
        page = context.new_page()
        page.goto(f"{BASE}/events", wait_until="domcontentloaded", timeout=90000)

        events_meta = None
        last_err = None
        for _ in range(10):
            try:
                events_meta = page.evaluate(
                    """async () => {
                        const r = await fetch('/api/events', { headers: { Accept: 'application/json' } });
                        if (!r.ok) throw new Error('HTTP ' + r.status);
                        return await r.json();
                    }"""
                )
                if isinstance(events_meta, list):
                    break
            except Exception as err:
                last_err = err
                events_meta = None
                page.wait_for_timeout(2000)
        if not isinstance(events_meta, list):
            browser.close()
            raise RuntimeError(f"ブラウザでも /api/events を取れませんでした: {last_err}")

        def get_leaderboard(eid):
            return page.evaluate(
                """async (id) => {
                    const r = await fetch('/api/events/' + id + '/leaderboard', {
                        headers: { Accept: 'application/json' }
                    });
                    if (!r.ok) throw new Error('HTTP ' + r.status);
                    return await r.json();
                }""",
                eid,
            )

        data = collect_finals(events_meta, get_leaderboard, now, cache)
        browser.close()
        return data


def pending_ended_events(cache: dict | None, prior: dict | None, now: datetime) -> list[dict] | None:
    """公式マスター上、取り込みが必要な終了イベント。取得失敗時は None。"""
    try:
        master = http_get_json(MASTER_EVENTS_URL)
    except Exception as err:
        print(f"公式イベント一覧の取得に失敗（{err}）。seka.ing を確認します")
        return None
    if not isinstance(master, list):
        return None

    cached = cache_by_id(cache)
    embedded_names = set()
    for rows in ((prior or {}).get("ranks") or {}).values():
        for row in rows:
            embedded_names.add(norm_name(row.get("eventName") or ""))

    now_ms = now.timestamp() * 1000
    grace_ms = GRACE.total_seconds() * 1000
    recent_ms = RECENT.total_seconds() * 1000
    pending = []
    for ev in master:
        name = str(ev.get("name") or "")
        if is_test_name(name):
            continue
        agg = ev.get("aggregateAt") or 0
        if not agg or agg > now_ms or (now_ms - agg) < grace_ms:
            continue
        eid = ev.get("id")
        if eid is None or int(eid) < SEKAING_SINCE_ID:
            continue
        old = cached.get(eid)
        missing_embedded = norm_name(name) not in embedded_names
        stale_recent = (now_ms - agg) <= recent_ms
        missing_cache = not old or not (old.get("finals") or {})
        incomplete = old and not set(TIERS).issubset({str(k) for k in old.get("finals") or {}})
        if missing_cache or missing_embedded or stale_recent or incomplete:
            pending.append({"id": eid, "name": name})
    return pending


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace("合わせ", "あわせ")
    s = s.replace("〜", "").replace("～", "")
    s = s.replace("♡", "").replace("♪", "")
    s = re.sub(r"[^\wぁ-んァ-ヴ一-龥]", "", s)
    s = s.lower()
    return NAME_ALIASES.get(s, s)


def days_from_range(starts_at, ends_at, fallback="") -> str:
    if fallback:
        return fallback
    try:
        a = datetime.fromisoformat(str(starts_at).replace("Z", "+00:00"))
        b = datetime.fromisoformat(str(ends_at).replace("Z", "+00:00"))
        hours = (b - a).total_seconds() / 3600
        days = max(1, int(round(hours / 24.0)))
        return f"{days}日"
    except (TypeError, ValueError):
        return ""


def map_unit(ev: dict) -> str:
    if ev.get("type") == "world_bloom":
        return "ワールズリンク"
    unit = ev.get("unit")
    if not unit:
        return "混合"
    return UNIT_MAP.get(str(unit), "混合")


def map_type(ev: dict) -> str:
    name = str(ev.get("name") or "")
    if "Memories" in name:
        return "Memories"
    return TYPE_LABEL.get(str(ev.get("type") or ""), str(ev.get("type") or ""))


_banner_maps: dict[str, dict] | None = None


def _pjsk_banner_label(unit_row: dict, chars: dict[int, str]) -> str:
    """pjsk.moe の Cover Character と同じ名前（診断用は下の名前）。"""
    cid = unit_row.get("gameCharacterId")
    given = chars.get(cid) or ""
    if not given:
        return ""
    if cid is None or int(cid) < 21:
        return given
    prefix = VS_UNIT_PREFIX.get(str(unit_row.get("unit") or ""), "")
    if not prefix:
        return given
    if given == "ミク":
        return prefix + "ミク"
    if given == "ルカ" and prefix == "ビビ":
        return "ビビルカ"
    return prefix + given


def _build_banner_maps() -> dict[str, dict]:
    """https://pjsk.moe/ja-jp/events/{id}/ の Cover Character。
    実体は metadata.pjsk.moe の eventStories.bannerGameCharacterUnitId。"""
    stories = http_get_json(f"{PJSK_MOE_MASTER}/eventStories.json")
    units = {int(u["id"]): u for u in http_get_json(f"{PJSK_MOE_MASTER}/gameCharacterUnits.json")}
    chars = {
        int(c["id"]): (c.get("givenName") or c.get("firstName") or "")
        for c in http_get_json(f"{PJSK_MOE_MASTER}/gameCharacters.json")
    }
    events = http_get_json(f"{PJSK_MOE_MASTER}/events.json")
    event_by_id = {int(e["id"]): e for e in events if e.get("id") is not None}

    by_id: dict[int, str] = {}
    by_name: dict[str, str] = {}
    for st in stories:
        eid = st.get("eventId")
        if eid is None:
            continue
        eid = int(eid)
        ev = event_by_id.get(eid) or {}
        name = str(ev.get("name") or "")
        if ev.get("eventType") == "world_bloom" or "Memories" in name or "テスト" in name:
            continue
        uid = st.get("bannerGameCharacterUnitId")
        unit_row = units.get(int(uid)) if uid is not None else None
        if not unit_row:
            continue
        label = _pjsk_banner_label(unit_row, chars)
        if not label:
            continue
        by_id[eid] = label
        if name:
            by_name[norm_name(name)] = label
    payload = {
        "source": "https://pjsk.moe/ja-jp/events/{id}/",
        "byId": {str(k): v for k, v in by_id.items()},
        "byName": by_name,
    }
    BANNER_CACHE.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"byId": by_id, "byName": by_name}


def banner_maps() -> dict[str, dict]:
    global _banner_maps
    if _banner_maps is not None:
        return _banner_maps
    try:
        _banner_maps = _build_banner_maps()
        return _banner_maps
    except Exception as err:
        print(f"pjsk.moe のバナー取得に失敗（{err}）")
    if BANNER_CACHE.exists():
        try:
            raw = json.loads(BANNER_CACHE.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and "byId" in raw:
                _banner_maps = {
                    "byId": {int(k): v for k, v in (raw.get("byId") or {}).items() if v},
                    "byName": dict(raw.get("byName") or {}),
                }
                return _banner_maps
            _banner_maps = {
                "byId": {int(k): v for k, v in raw.items() if v},
                "byName": {},
            }
            return _banner_maps
        except (TypeError, ValueError):
            pass
    _banner_maps = {"byId": {}, "byName": {}}
    return _banner_maps


def infer_banner(ev: dict, event_type: str) -> str:
    if event_type in ("ワールドリンク", "Memories") or ev.get("type") == "world_bloom":
        return ""
    if "Memories" in str(ev.get("name") or ""):
        return ""
    maps = banner_maps()
    eid = ev.get("id")
    if eid is not None:
        hit = maps["byId"].get(int(eid))
        if hit:
            return hit
    return maps["byName"].get(norm_name(str(ev.get("name") or "")), "")


def apply_pjsk_banners(merged: list[dict], stats: dict) -> None:
    maps = banner_maps()
    by_name = maps.get("byName") or {}
    filled = 0
    for ev in merged:
        if ev.get("eventType") in ("ワールドリンク", "Memories"):
            continue
        if "Memories" in str(ev.get("eventName") or ""):
            continue
        label = by_name.get(norm_name(ev.get("eventName") or ""))
        if not label:
            continue
        if ev.get("banner") != label:
            ev["banner"] = label
            filled += 1
    stats["banners_filled"] = filled


def existing_events_by_norm(prior: dict | None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not prior:
        return out
    for tier, rows in (prior.get("ranks") or {}).items():
        for row in rows:
            name = row.get("eventName") or ""
            key = norm_name(name)
            ev = out.setdefault(
                key,
                {
                    "eventName": name,
                    "banner": row.get("banner") or "",
                    "unit": row.get("unit") or "",
                    "eventType": row.get("eventType") or "",
                    "days": row.get("days") or "",
                    "bonus": row.get("bonus") or "",
                    "points": {},
                },
            )
            pts = row.get("points")
            if pts is not None:
                ev["points"][str(tier)] = int(pts)
            for field in ("banner", "unit", "eventType", "days", "bonus"):
                if not ev[field] and row.get(field):
                    ev[field] = row[field]
    return out


def ordered_unique(values: set, prior: list | None) -> list:
    seen = set()
    out = []
    for v in prior or []:
        if v in values and v not in seen:
            out.append(v)
            seen.add(v)
    for v in sorted(values):
        if v not in seen:
            out.append(v)
            seen.add(v)
    return out


def merge(prior: dict | None, seka: dict) -> tuple[dict, dict]:
    se_events = seka.get("events") or []
    existing = existing_events_by_norm(prior)
    used = set()
    merged = []
    stats = {"src": len(se_events), "updated": 0, "added": 0, "kept": 0, "banners_filled": 0}

    for se in se_events:
        name = str(se.get("name") or "").strip()
        if not name:
            continue
        key = norm_name(name)
        old = existing.get(key)
        finals = se.get("finals") or {}
        if old:
            used.add(key)
            stats["updated"] += 1
            banner = old.get("banner") or ""
            bonus = old.get("bonus") or ""
            days = days_from_range(se.get("starts_at"), se.get("ends_at"), old.get("days") or "")
            unit = old.get("unit") or map_unit(se)
            event_type = map_type(se) or old.get("eventType") or ""
            points = dict(old.get("points") or {})
        else:
            stats["added"] += 1
            banner = ""
            bonus = ""
            days = days_from_range(se.get("starts_at"), se.get("ends_at"))
            unit = map_unit(se)
            event_type = map_type(se)
            points = {}

        for t, v in finals.items():
            ts = str(t)
            if ts not in TIERS:
                continue
            try:
                points[ts] = int(round(float(v)))
            except (TypeError, ValueError):
                continue

        merged.append(
            {
                "eventName": name,
                "banner": banner,
                "unit": unit,
                "eventType": event_type,
                "days": days,
                "bonus": bonus,
                "points": points,
            }
        )

    for key, old in existing.items():
        if key in used:
            continue
        stats["kept"] += 1
        merged.append(
            {
                "eventName": old["eventName"],
                "banner": old.get("banner") or "",
                "unit": old.get("unit") or "",
                "eventType": old.get("eventType") or "",
                "days": old.get("days") or "",
                "bonus": old.get("bonus") or "",
                "points": {t: p for t, p in old["points"].items() if p},
            }
        )

    apply_pjsk_banners(merged, stats)

    ranks = {t: [] for t in TIERS}
    for ev in merged:
        for t, pts in ev["points"].items():
            if t not in ranks:
                continue
            ranks[t].append(
                {
                    "eventName": ev["eventName"],
                    "pointsDisplay": points_display(pts),
                    "eventType": ev["eventType"],
                    "banner": ev["banner"],
                    "unit": ev["unit"],
                    "days": ev["days"],
                    "bonus": ev["bonus"],
                    "points": pts,
                }
            )
    for t in TIERS:
        ranks[t].sort(key=lambda x: -x["points"])

    banner_vals = {row["banner"] for t in TIERS for row in ranks[t] if row["banner"]}
    unit_vals = {row["unit"] for t in TIERS for row in ranks[t] if row["unit"]}
    data = {
        "source": "https://jp.seka.ing （スナップショットのある終了イベント）+ 既存のそれ以前",
        "ranks": {t: [{k: row[k] for k in ROW_KEYS} for row in ranks[t]] for t in TIERS},
        "banners": ordered_unique(banner_vals, prior.get("banners") if prior else None),
        "units": ordered_unique(unit_vals, prior.get("units") if prior else None),
    }
    return data, stats


def write_outputs(data: dict) -> None:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    OUT_JS.write_text(
        "/** 自動生成: python3 tools/import-border-sekaing.py"
        "（元: https://jp.seka.ing ） */\n"
        f"const EMBEDDED_BORDER_DATA = {payload};\n",
        encoding="utf-8",
    )
    OUT_JSON.write_text(payload + "\n", encoding="utf-8")


def acquire_seka(args, cache: dict | None) -> dict:
    if args.from_file:
        print(f"ファイルから読込: {args.from_file}")
        return load_cache(args.from_file)

    errors = []
    if not args.browser:
        try:
            data = fetch_from_site(cache)
            print(f"jp.seka.ing から HTTP 取得（キャッシュ更新: {CACHE}）")
            return data
        except Exception as err:
            errors.append(f"HTTP: {err}")
            print(f"HTTP 取得失敗（{err}）")

    try:
        data = fetch_from_browser(cache)
        print(f"jp.seka.ing をブラウザで取得（キャッシュ更新: {CACHE}）")
        return data
    except Exception as err:
        errors.append(f"browser: {err}")
        print(f"ブラウザ取得失敗（{err}）")

    if cache and cache.get("events"):
        print(f"既存キャッシュを使う: {CACHE}")
        return cache
    raise SystemExit("jp.seka.ing を取得できず、キャッシュもありません: " + " / ".join(errors))


def print_summary(data: dict, stats: dict) -> None:
    counts = " / ".join(f"T{t}:{len(data['ranks'][t])}" for t in TIERS)
    print(f"再生成完了: {OUT_JS}")
    print(f"  {OUT_JSON}")
    print(
        f"  seka.ing {stats['src']} 件 → 更新 {stats['updated']} / 追加 {stats['added']} / 既存のみ残し {stats['kept']}"
        + (f" / バナー補完 {stats['banners_filled']}" if stats.get("banners_filled") else "")
    )
    print(f"  順位帯: {counts}")
    print(f"  バナー {len(data['banners'])}件 / ユニット {len(data['units'])}件 {data['units']}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-file", type=Path, default=None, help="seka.ing から保存した finals JSON")
    ap.add_argument("--auto", action="store_true", help="新規の終了イベントが無ければ何もしない")
    ap.add_argument("--check", action="store_true", help="取り込みが必要かだけ判定して終了する")
    ap.add_argument("--browser", action="store_true", help="最初から Playwright で取得する")
    args = ap.parse_args()

    prior = load_existing_js()
    cache = load_cache(CACHE) if CACHE.exists() else None
    now = datetime.now(timezone.utc)

    if (args.auto or args.check) and not args.from_file:
        pending = pending_ended_events(cache, prior, now)
        if pending is not None and not pending:
            print("SKIP: 新規の終了イベントはありません")
            return
        if pending:
            names = ", ".join(f"#{p['id']} {p['name']}" for p in pending[:8])
            extra = f" ほか{len(pending) - 8}件" if len(pending) > 8 else ""
            print(f"NEED: {names}{extra}")
        else:
            print("NEED: 公式一覧を確認できなかったので取得します")
        if args.check:
            return

    seka = acquire_seka(args, cache)
    if not seka.get("events"):
        raise SystemExit("seka.ing の finals が空です")
    data, stats = merge(prior, seka)
    write_outputs(data)
    print_summary(data, stats)
    if seka.get("refreshed") is not None:
        print(f"  今回リーダーボード取得: {seka['refreshed']} 件")


if __name__ == "__main__":
    main()
