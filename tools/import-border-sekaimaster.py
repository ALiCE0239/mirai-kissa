#!/usr/bin/env python3
"""Sekai-Master の歴代ボーダー（実測終値）を取り込み、
js/border-rankings-data.js と data/border-rankings.json を再生成する。

取得元: https://sekaimaster.pages.dev/api/border/finals
  （画面: https://sekaimaster.pages.dev/border ）

Sekai-Master が持つ順位帯は 50/100/200/500/1000/2000。
既存データの T10 / T5000（スプレッドシート由来）は残し、
重なるイベントはバナー・ボーナスを引き継ぎつつ 50〜2000 を実測で更新する。

使い方:
  python3 tools/import-border-sekaimaster.py
"""
from __future__ import annotations

import json
import re
import subprocess
import unicodedata
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_JS = ROOT / "js" / "border-rankings-data.js"
OUT_JSON = ROOT / "data" / "border-rankings.json"
FINALS_URL = "https://sekaimaster.pages.dev/api/border/finals"

TIERS = ["10", "50", "100", "200", "500", "1000", "2000", "5000"]
SM_TIERS = ["50", "100", "200", "500", "1000", "2000"]
KEEP_TIERS = ["10", "5000"]  # Sekai-Master に無いので既存を維持
ROW_KEYS = ["eventName", "pointsDisplay", "eventType", "banner", "unit", "days", "bonus", "points"]

UNIT_MAP = {
    "light_sound": "レオニ",
    "idol": "モモジャン",
    "street": "ビビバス",
    "theme_park": "ワンダショ",
    "school_refusal": "ニーゴ",
    "none": "混合",
}

# 表記ゆれ（正規化後のキー → 同一イベント）
NAME_ALIASES = {
    "aweakeningbeat": "awakeningbeat",
    "parallelharmonious": "parallelharmonies",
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


def fetch_finals() -> dict:
    req = urllib.request.Request(
        FINALS_URL,
        headers={"User-Agent": "MiraiKissaBorderImport/1.0 (+https://39cafe.fictionscale.jp/)"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return json.loads(res.read().decode("utf-8"))
    except Exception:
        raw = subprocess.check_output(
            ["curl", "-sL", "-A", "MiraiKissaBorderImport/1.0", FINALS_URL],
            timeout=30,
        )
        return json.loads(raw.decode("utf-8"))


def norm_name(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = s.replace("合わせ", "あわせ")
    s = s.replace("〜", "").replace("～", "")
    s = s.replace("♡", "").replace("♪", "")
    s = re.sub(r"[^\wぁ-んァ-ヴ一-龥]", "", s)
    s = s.lower()
    return NAME_ALIASES.get(s, s)


def days_label(raw) -> str:
    if raw is None or raw == "":
        return ""
    s = str(raw).strip()
    if s.endswith("日"):
        return s
    try:
        n = int(float(s))
        return f"{n}日"
    except ValueError:
        return s


def map_unit(sm_event: dict) -> str:
    if sm_event.get("type") == "world_bloom":
        return "ワールズリンク"
    return UNIT_MAP.get(str(sm_event.get("unit") or "none"), "混合")


def existing_events_by_norm(prior: dict | None) -> dict[str, dict]:
    """イベント名正規化キー → 既存メタ + 順位帯ポイント。"""
    out: dict[str, dict] = {}
    if not prior:
        return out
    ranks = prior.get("ranks") or {}
    for tier, rows in ranks.items():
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
    for v in sorted(values, key=lambda x: x):
        if v not in seen:
            out.append(v)
            seen.add(v)
    return out


def merge(prior: dict | None, sm: dict) -> tuple[dict, dict]:
    sm_events = sm.get("events") or []
    existing = existing_events_by_norm(prior)
    used_existing = set()
    merged = []
    stats = {
        "sm": len(sm_events),
        "updated": 0,
        "added": 0,
        "renamed": 0,
        "kept_only_ours": 0,
    }

    for se in sm_events:
        name = str(se.get("name") or "").strip()
        if not name:
            continue
        key = norm_name(name)
        old = existing.get(key)
        finals = se.get("finals") or {}
        points = {}
        if old:
            used_existing.add(key)
            # T10 / T5000 は既存を維持
            for t in KEEP_TIERS:
                if t in old["points"]:
                    points[t] = old["points"][t]
            stats["updated"] += 1
            if old["eventName"] != name:
                stats["renamed"] += 1
            banner = old.get("banner") or ""
            bonus = old.get("bonus") or ""
            days = old.get("days") or days_label(se.get("days"))
            # ユニットは既存があれば維持（バナー診断と揃える）。新規は SM から。
            unit = old.get("unit") or map_unit(se)
            event_type = se.get("typeLabel") or old.get("eventType") or ""
        else:
            stats["added"] += 1
            banner = ""
            bonus = ""
            days = days_label(se.get("days"))
            unit = map_unit(se)
            event_type = se.get("typeLabel") or ""

        for t in SM_TIERS:
            v = finals.get(t)
            if v is None:
                continue
            try:
                points[t] = int(round(float(v)))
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

    # Sekai-Master に無い既存イベント（T10/T5000 のみ等）は残す
    for key, old in existing.items():
        if key in used_existing:
            continue
        stats["kept_only_ours"] += 1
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
        "source": "Sekai-Master /api/border/finals + 既存T10/T5000",
        "ranks": {t: [{k: row[k] for k in ROW_KEYS} for row in ranks[t]] for t in TIERS},
        "banners": ordered_unique(banner_vals, prior.get("banners") if prior else None),
        "units": ordered_unique(unit_vals, prior.get("units") if prior else None),
    }
    return data, stats


def write_outputs(data: dict) -> None:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    OUT_JS.write_text(
        "/** 自動生成: python3 tools/import-border-sekaimaster.py"
        "（元: https://sekaimaster.pages.dev/api/border/finals ） */\n"
        f"const EMBEDDED_BORDER_DATA = {payload};\n",
        encoding="utf-8",
    )
    OUT_JSON.write_text(payload + "\n", encoding="utf-8")


def main() -> None:
    prior = load_existing_js()
    sm = fetch_finals()
    if not sm.get("events"):
        raise SystemExit("Sekai-Master の finals が空です")
    data, stats = merge(prior, sm)
    write_outputs(data)
    counts = " / ".join(f"T{t}:{len(data['ranks'][t])}" for t in TIERS)
    print(f"再生成完了: {OUT_JS}")
    print(f"  {OUT_JSON}")
    print(f"  Sekai-Master {stats['sm']} 件 → 更新 {stats['updated']} / 追加 {stats['added']} / 改名 {stats['renamed']} / 既存のみ残し {stats['kept_only_ours']}")
    print(f"  順位帯: {counts}")
    print(f"  バナー {len(data['banners'])}件 / ユニット {len(data['units'])}件 {data['units']}")


if __name__ == "__main__":
    main()
