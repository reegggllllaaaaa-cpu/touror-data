#!/usr/bin/env python
"""時段管制（*:conditional）正規化：apply_curated.py 寫 final.pbf 前呼叫，讓 Valhalla 讀得懂、不誤判。

Valhalla 3.9.3 建圖時把 access/motor_vehicle/motorcycle… 的 :conditional 解析成 timed denied/allowed，
算路帶 date_time 才生效。OSM 原值常有它讀不懂或會讀錯的寫法，這裡統一改寫：
・非時間條件整段移除（排氣量 displacement / cc、重量 10t、wet 等）：牌照分級交給 App 既有機制，tiles 不擋紅黃牌。
  原值存 touror:orig_<key>，標 touror:cond_fix。
・時間寫法正規化：多餘空格（23: 00、Mo - Fr、07:00 - 09:00）、補零（7:10→07:10）、
  超過 24 時（00:00-48:00→全天、18:00-26:00→18:00-02:00）、24:00→23:59、No→no。
  逗號列出的多段時間／多組星期拆成以 ; 分隔的子條件（Valhalla 對逗號清單支援不穩）。
・PH（國定假日）/SH（學校假期）Valhalla 不支援，保守處理：
  禁止類（no/private/destination…）→ "PH off"/"SH off" 刪除＝假日照樣管制；含 PH/SH 的星期清單改成每天（Mo-Su）。
  允許類（yes/designated/permissive）→ PH/SH 從星期清單拿掉；只剩 PH/SH 的子條件刪除（假日不放行）。
每一筆改寫都記進 stats，供 apply_curated.log 與 時段管制提醒.json。"""
import math
import re

KEY_RE = re.compile(r"^(access|vehicle|motor_vehicle|motorcycle|moped|motorcar|oneway)(:forward|:backward)?:conditional$")
# 這些 key 會影響 Valhalla 機車算路；其餘（moped、motorcar、oneway）只做提醒／正規化
MOTO_ROUTING_KEYS = {"access", "vehicle", "motor_vehicle", "motorcycle"}
APPLIES = {"access": "所有交通方式", "vehicle": "所有車輛", "motor_vehicle": "機動車輛（含機車）",
           "motorcycle": "機車", "moped": "輕型機車", "motorcar": "汽車（機車不受限）", "oneway": "所有車輛（時段單行）"}
DENY_VALUES = {"no", "private", "destination", "delivery", "customers", "permit", "agricultural", "forestry", "-1"}
DAY = r"(?:Mo|Tu|We|Th|Fr|Sa|Su)"
DAYS_ORDER = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
DAYSPEC_RE = re.compile(r"^(?:%s(?:-%s)?|PH|SH)(?:,(?:%s(?:-%s)?|PH|SH))*$" % (DAY, DAY, DAY, DAY))
DATE_RE = re.compile(r"\b(?:19|20)\d\d\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b")
TIMES_RE = re.compile(r"^\d\d:\d\d-\d\d:\d\d(?:,\d\d:\d\d-\d\d:\d\d)*$")


def split_top(s, sep=";"):
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(": depth += 1
        elif ch == ")": depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            out.append(cur); cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x for x in (y.strip() for y in out) if x]


def parse_rules(value):
    """'no @ (A; B); yes @ C' -> [('no', 'A; B'), ('yes', 'C')]；沒有 @ 的片段接到前一條條件。"""
    rules = []
    for seg in split_top(value):
        if "@" in seg:
            v, c = seg.split("@", 1)
            rules.append([v.strip(), c.strip()])
        elif rules:
            rules[-1][1] += "; " + seg
        else:
            return None
    out = []
    for v, c in rules:
        c = c.strip()
        if c.startswith("(") and c.endswith(")"): c = c[1:-1]
        out.append((v.strip().lower(), c.strip()))
    return out


def _fix_hhmm(m):
    return "%02d:%s" % (int(m.group(1)), m.group(2))


def _fix_range(a, b):
    ha, hb = int(a[:2]), int(b[:2])
    if ha >= 24: ha -= 24
    if hb > 24:
        if ha == 0 and hb >= 48: return "00:00", "23:59"
        hb -= 24
    a = "%02d:%s" % (ha, a[3:])
    b = "23:59" if (hb == 24 and b[3:] == "00") or (hb == 0 and b[3:] == "00" and ha > 0) else "%02d:%s" % (hb, b[3:])
    return a, b


def normalize_sub(sub, deny, notes):
    """單一子條件（例如 'Mo-Fr 07:00-09:00,12:00-13:00'）→ 正規化後的子條件清單；非時間條件回傳 None。"""
    s = re.sub(r"\s*-\s*", "-", sub.strip())
    s = re.sub(r"\s*:\s*", ":", s)
    s = re.sub(r"\s*,\s*", ",", s)
    s = re.sub(r"\b(\d{1,2}):(\d\d)\b", _fix_hhmm, s)
    s = re.sub(r"\s+", " ", s).strip()
    if re.fullmatch(r"(?:PH|SH)(?:,(?:PH|SH))? off", s):
        notes.append("刪除 %s（%s）" % (s, "假日照樣管制" if deny else "Valhalla 不支援"))
        return []
    parts = s.split(" ")
    if len(parts) == 1:
        days, times = (None, parts[0]) if TIMES_RE.match(parts[0]) else (parts[0], None)
    elif len(parts) == 2:
        days, times = parts
    else:
        return None
    if days is not None and not DAYSPEC_RE.match(days): return None
    if times is not None and not TIMES_RE.match(times): return None
    day_list = [None]
    if days is not None:
        items = days.split(",")
        hol = [x for x in items if x in ("PH", "SH")]
        rest = [x for x in items if x not in ("PH", "SH")]
        if hol:
            if deny:
                notes.append("%s 改成每天（%s 無法判斷，保守管制）" % (days, "/".join(hol))); rest = ["Mo-Su"]
            else:
                notes.append("%s 拿掉 %s（假日不放行）" % (days, "/".join(hol)))
                if not rest: return []
        day_list = rest
    time_list = [None]
    if times is not None:
        time_list = []
        for r in times.split(","):
            a, b = r.split("-")
            fa, fb = _fix_range(a, b)
            if (fa, fb) != (a, b): notes.append("%s-%s 改成 %s-%s" % (a, b, fa, fb))
            time_list.append(fa + "-" + fb)
    return [" ".join(x for x in (d, t) if x) for d in day_list for t in time_list]


def normalize_value(value):
    """回傳 (新值或 None＝整個 tag 移除, notes, kind)；kind: 'time'＝保留時間條件、'dropped'＝全是非時間條件、'unparsed'。"""
    rules = parse_rules(value)
    notes = []
    if rules is None: return None, ["無法解析，移除：" + value], "unparsed"
    merged = {}
    order = []
    for v, c in rules:
        deny = v in DENY_VALUES
        subs = []
        c = re.sub(r",\s*((?:PH|SH)\s+off)\b", r"; \1", c)
        if DATE_RE.search(c):  # 日期區間（施工封閉等）：Valhalla 原本怎麼讀就怎麼讀，不改
            return value, ["含日期區間，維持原值"], "keep"
        for sub in split_top(c):
            r = normalize_sub(sub, deny, notes)
            if r is None:
                notes.append("非時間條件移除：%s @ %s" % (v, sub.strip())); continue
            subs.extend(r)
        if not subs: continue
        if v not in merged: merged[v] = []; order.append(v)
        for x in subs:
            if x not in merged[v]: merged[v].append(x)
    if not order:
        return None, notes, "dropped"
    return "; ".join("%s @ (%s)" % (v, "; ".join(merged[v])) for v in order), notes, "time"


DISP_RE = re.compile(r"^(?:displacement\s*)?(>=|>|<=|<)\s*(\d+)\s*cc$")  # 也收省略 displacement 的「no @ <=250 cc」
ONEWAY_FWD_VALUES = {"yes", "1", "true"}


def displacement_ban(tags):
    """motorcycle=no ＋ motorcycle:conditional 只有「yes @ (displacement >= 250 cc)」這類排氣量放行：
    語意是白牌（≤250cc）禁行、黃紅牌可走。tiles 若照留 motorcycle=no 會把所有機車擋死，
    改交給 App 依牌照處理（禁行機車走廊）。回傳 (方向 forward|backward|both, 門檻cc) 或 None。
    只認門檻 250/251（>=250、>250、>=251＝黃紅牌放行）；其他門檻（例如只放紅牌）維持 tiles 擋死（保守）。
    同義寫法（主管 2026-11-27 裁示）：motorcycle 未標／yes／designated／permissive 時，
    「no @ (displacement <= 250 cc)」（或 < 251、<= 249… 換算後黃紅牌放行門檻 250/251）與「yes @ (displacement >= 250 cc)」
    也是白牌禁、黃紅牌可走 → 同樣進走廊；這類 tiles 不改（fix_tags 已移除排氣量條件，tiles 不擋黃紅牌）。
    混了時間條件或其他門檻 → None（排氣量部分照 fix_tags 移除）。"""
    base = tags.get("motorcycle")
    if "highway" not in tags or base not in ("no", None, "yes", "designated", "permissive"): return None
    rules = parse_rules(tags.get("motorcycle:conditional", ""))
    if not rules: return None
    cc = None
    for v, c in rules:
        if v not in ("yes", "no") or (v == "no" and base == "no"): return None
        for sub in split_top(c):
            m = DISP_RE.match(sub.strip())
            if not m: return None
            op, x = m.group(1), int(m.group(2))
            if v == "yes":
                if op not in (">=", ">"): return None
                n = x + (1 if op == ">" else 0)
            else:  # no @ 小排氣量 → 放行門檻＝上限＋1
                if op not in ("<=", "<"): return None
                n = x + (1 if op == "<=" else 0)
            if n not in (250, 251): return None
            cc = n
    ow = tags.get("oneway", "no")
    return ("forward" if ow in ONEWAY_FWD_VALUES else "backward" if ow == "-1" else "both"), cc


def plate_corridor_enabled(env=None):
    """PLATE_CORRIDOR_FROM_OSM=1 才把 OSM 排氣量條件路段改進禁行機車走廊（tiles 拿掉 motorcycle=no）。
    預設關：App 目前只讀打包的 rules_with_plate.json、不讀 禁行機車走廊.json，開了會讓白牌在 App 被放行（違法導航）。"""
    import os
    return (os.environ if env is None else env).get("PLATE_CORRIDOR_FROM_OSM", "0").strip() == "1"


def plate_corridor_tags(orig, fixed, direction, enabled):
    """排氣量條件路段（displacement_ban 命中）寫進 tiles 的標籤。
    orig：原始 OSM 標籤；fixed：fix_tags 之後的標籤；direction：displacement_ban 的方向。
    enabled=False（預設）：motorcycle、motorcycle:conditional 還原為原始值，tiles 行為與 main 相同。
    enabled=True：原本 motorcycle=no 才拿掉（改標 touror:orig_motorcycle），並標 touror:moto_ban 交 App 走廊。"""
    t = dict(fixed)
    if not enabled:
        for k in ("motorcycle", "motorcycle:conditional"):
            if k in orig: t[k] = orig[k]
            else: t.pop(k, None)
            t.pop("touror:orig_" + k, None)
        if "touror:cond_fix" not in orig and not any(k.startswith("touror:orig_") for k in t):
            t.pop("touror:cond_fix", None)  # 其他 *:conditional 沒被改寫 → 拿掉正規化記號，與原始一致
        return t
    if t.get("motorcycle") == "no":  # 只有原本 motorcycle=no 才改 tiles；未標／yes 的同義寫法 tiles 不動、只進走廊
        t.pop("motorcycle"); t["touror:orig_motorcycle"] = "no"
    t["touror:moto_ban"] = "white_green:" + direction
    return t


def fix_tags(tags):
    """tags: dict。回傳 (新 tags dict, changes)；changes: [(key, 原值, 新值或 None, notes, kind)]。沒變動回傳原 dict。"""
    changes = []
    out = None
    for k in list(tags):
        if not KEY_RE.match(k): continue
        old = tags[k]
        new, notes, kind = normalize_value(old)
        if new == old: continue
        if out is None: out = dict(tags)
        if new is None: out.pop(k)
        else: out[k] = new
        out["touror:orig_" + k] = old
        changes.append((k, old, new, notes, kind))
    if out is None: return tags, []
    out["touror:cond_fix"] = "yes"
    return out, changes


def simplify(pts, tol_m=5.0):
    """Douglas-Peucker（公尺，局部平面近似）；pts=[(lat, lon)]。"""
    if len(pts) <= 2: return list(pts)
    lat0 = math.radians(sum(p[0] for p in pts) / len(pts))
    xy = [(p[1] * 111320 * math.cos(lat0), p[0] * 110540) for p in pts]
    keep = [False] * len(pts); keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (x1, y1), (x2, y2) = xy[i], xy[j]
        dx, dy = x2 - x1, y2 - y1; L = math.hypot(dx, dy) or 1e-9
        best, bk = -1, -1
        for k in range(i + 1, j):
            d = abs(dy * (xy[k][0] - x1) - dx * (xy[k][1] - y1)) / L
            if d > best: best, bk = d, k
        if best > tol_m:
            keep[bk] = True; stack += [(i, bk), (bk, j)]
    return [p for p, k in zip(pts, keep) if k]


def reminder_entry(way_id, tags, orig_tags, pts):
    """時段管制提醒.json 的一筆（只收仍有時間條件的 key）；沒有就回傳 None。"""
    rules = []
    for k, v in sorted(tags.items()):
        m = KEY_RE.match(k)
        if not m: continue
        base = m.group(1)
        rules.append({"key": k, "original": orig_tags.get(k, v), "normalized": v, "applies_to": APPLIES[base],
                      "affects_motorcycle_routing": base in MOTO_ROUTING_KEYS,
                      "direction": (m.group(2) or "")[1:] or "both"})
    if not rules or len(pts) < 2: return None
    return {"id": "timed-%d" % way_id, "osm_way_id": way_id, "road": tags.get("name", ""), "highway": tags.get("highway", ""),
            "oneway": tags.get("oneway", "no"), "rules": rules,
            "line": [[round(lon, 6), round(lat, 6)] for lat, lon in simplify(pts)]}
