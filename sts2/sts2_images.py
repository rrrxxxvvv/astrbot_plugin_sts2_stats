from __future__ import annotations

import io
from typing import Any

from PIL import Image, ImageDraw

from .image_utils import _load_font, _truncate_text, _wrap_text
from .sts2_insights import metrics, timing
from .sts2_spirenet import load_snapshot, relic_section
from .sts2_client import STS2_ENTITY_TYPES, strip_sts2_markup

W = 1080
PAD = 30
BG = (18, 20, 28)
BG_HDR = (28, 32, 48)
BG_ROW = (23, 26, 38)
BG_CARD = (31, 36, 54)
TEXT = (224, 229, 240)
SUB = (155, 164, 184)
DIM = (96, 106, 130)
SEP = (48, 55, 78)
ACCENT = (190, 146, 72)

RARITY_COLORS = {
    "Basic": (130, 136, 148),
    "Common": (214, 218, 225),
    "Uncommon": (96, 150, 224),
    "Rare": (225, 175, 72),
    "Ancient": (190, 115, 220),
    "Boss": (230, 100, 80),
    "Special": (130, 210, 150),
}


def _buf(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def _fit_image(
    icon_bytes: bytes | None,
    max_w: int,
    max_h: int,
) -> Image.Image:
    if not icon_bytes:
        return Image.new("RGBA", (max_w, max_h), (52, 58, 76, 255))
    try:
        src = Image.open(io.BytesIO(icon_bytes)).convert("RGBA")
        src.thumbnail((max_w, max_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (max_w, max_h), (0, 0, 0, 0))
        canvas.paste(src, ((max_w - src.width) // 2, (max_h - src.height) // 2), src)
        return canvas
    except Exception:
        return Image.new("RGBA", (max_w, max_h), (65, 72, 92, 255))


_DISPLAY_NAMES = {
    "ironclad":"铁甲战士", "silent":"静默猎手", "defect":"故障机器人",
    "regent":"储君", "necrobinder":"亡灵契约师", "fool":"愚者",
    "shared":"通用", "colorless":"无色", "curse":"诅咒", "basic":"基础",
    "attack":"攻击", "defend":"防御", "skill":"技能", "power":"能力",
    "buff":"增益", "debuff":"减益", "status":"状态", "summon":"召唤",
    "boss":"首领", "elite":"精英", "normal":"普通", "event":"事件",
    "common":"普通", "uncommon":"罕见", "rare":"稀有", "ancient":"先古",
    "sleep":"睡眠", "stun":"眩晕", "escape":"逃跑", "heal":"治疗",
    "unknown":"未知", "repeat":"重复",
}


def _display(value):
    return _DISPLAY_NAMES.get(str(value).lower(), str(value))


def _local_meta(item):
    return {**item, **{k:_display(item[k]) for k in
            ("pool","type","rarity","color","stack_type") if item.get(k)}}


def _format_meta(item: dict[str, Any], type_key: str) -> list[str]:
    if type_key == "cards":
        cost = item.get("cost")
        if item.get("is_x_cost"):
            cost = "X"
        bits = [f"费用 {cost if cost is not None else '—'}", item.get("type"), item.get("rarity"), item.get("color")]
        vals = []
        for label, key in (("伤害", "damage"), ("格挡", "block"), ("次数", "hit_count"), ("抽牌", "cards_draw"), ("能量", "energy_gain")):
            if item.get(key) is not None:
                vals.append(f"{label} {item.get(key)}")
        return [" · ".join(str(x) for x in bits if x), " · ".join(vals)]
    if type_key in {"relics", "potions"}:
        return [" · ".join(str(x) for x in (item.get("rarity"), item.get("pool")) if x)]
    if type_key == "monsters":
        hp = f"生命 {item.get('min_hp') or '—'}"
        if item.get("max_hp"):
            hp += f"-{item.get('max_hp')}"
        hp_a = ""
        if item.get("min_hp_ascension"):
            hp_a = f"进阶 {item.get('min_hp_ascension')}"
            if item.get("max_hp_ascension"):
                hp_a += f"-{item.get('max_hp_ascension')}"
        return [" · ".join(str(x) for x in (item.get("type"), hp, hp_a) if x)]
    if type_key == "events":
        return [" · ".join(str(x) for x in (item.get("type"), item.get("act"), item.get("epithet")) if x)]
    if type_key == "powers":
        return [" · ".join(str(x) for x in (item.get("type"), item.get("stack_type")) if x)]
    if type_key == "characters":
        return [
            f"生命 {item.get('starting_hp', '—')} · 金币 {item.get('starting_gold', '—')} · 能量 {item.get('max_energy', '—')}",
            "初始遗物：" + "、".join(item.get("starting_relics") or []) if item.get("starting_relics") else "",
        ]
    return []


def _description(item: dict[str, Any], type_key: str) -> str:
    if type_key == "monsters":
        moves = item.get("moves") or []
        if isinstance(moves, list) and moves:
            lines = []
            pattern = _monster_attack_pattern(item, moves)
            if pattern:
                lines.append(f"行动模式：{pattern.replace('->', ' → ').replace('repeat','重复')}")
            for m in moves:
                if not isinstance(m, dict):
                    lines.append(str(m))
                    continue
                name = str(m.get("name") or m.get("id") or "未知行动")
                parts = []
                intent = m.get("intent")
                if intent:
                    parts.append("意图 " + " + ".join(_display(v.strip()) for v in str(intent).split("+")))
                damage = m.get("damage") or {}
                if isinstance(damage, dict) and (damage.get("normal") is not None or damage.get("ascension") is not None):
                    dmg = f"伤害 {damage.get('normal', '—')}"
                    if damage.get("ascension") is not None:
                        dmg += f"/进阶 {damage.get('ascension')}"
                    if damage.get("hit_count"):
                        dmg += f" x{damage.get('hit_count')}"
                    parts.append(dmg)
                if m.get("block") is not None:
                    parts.append(f"格挡 {m.get('block')}")
                if m.get("heal") is not None:
                    parts.append(f"治疗 {m.get('heal')}")
                powers = m.get("powers") or []
                if isinstance(powers, list) and powers:
                    power_bits = []
                    for p in powers:
                        if isinstance(p, dict):
                            pid = p.get("id") or p.get("power") or p.get("name") or "能力"
                            amount = p.get("amount") or p.get("stacks")
                            target = p.get("target")
                            power_bits.append(f"{pid}{amount if amount is not None else ''}{'→' + str(target) if target else ''}")
                        else:
                            power_bits.append(str(p))
                    parts.append("能力 " + "、".join(power_bits))
                detail = " · ".join(parts) if parts else "暂无数值"
                lines.append(f"{name}：{detail}")
            return "\n".join(lines)
        return "暂无技能轮转数据。"
    if type_key == "characters":
        return strip_sts2_markup(item.get("description"))
    text = item.get("description") or item.get("flavor") or item.get("dialogue") or ""
    if isinstance(text, list):
        text = " / ".join(str(x) for x in text[:6])
    return strip_sts2_markup(text) or "暂无描述。"


def _monster_attack_pattern(item: dict[str, Any], moves: list[Any]) -> str:
    raw = item.get("attack_pattern")
    if isinstance(raw, dict):
        text = raw.get("description") or raw.get("pattern") or raw.get("name")
        if text:
            return _normalize_monster_pattern_text(text)
    elif isinstance(raw, list):
        names = []
        move_names = {
            str(m.get("id") or ""): str(m.get("name") or m.get("id") or "")
            for m in moves
            if isinstance(m, dict)
        }
        for entry in raw:
            if isinstance(entry, dict):
                text = entry.get("description") or entry.get("name") or move_names.get(str(entry.get("id") or ""))
            else:
                text = move_names.get(str(entry), entry)
            if text:
                names.append(str(text))
        if names:
            return _normalize_monster_pattern_text("->".join(names))
    else:
        text = strip_sts2_markup(raw)
        if text and not all(key in text for key in ("'type'", "'id'", "'description'")):
            return _normalize_monster_pattern_text(text)

    description = item.get("description")
    if isinstance(description, str) and "repeat" in description.lower():
        return _normalize_monster_pattern_text(description)
    return ""


def _normalize_monster_pattern_text(text: object) -> str:
    s = strip_sts2_markup(text)
    s = s.replace("->", "→").replace("⇒", "→")
    s = "→".join(part.strip() for part in s.split("→") if part.strip())
    return s.replace("→", "->")


def _apply_upgrade_value(base: object, upgrade_value: object) -> object:
    if isinstance(base, (int, float)):
        if isinstance(upgrade_value, str):
            s = upgrade_value.strip()
            if s.startswith(("+", "-")):
                try:
                    return base + int(s)
                except ValueError:
                    try:
                        return base + float(s)
                    except ValueError:
                        return upgrade_value
        return upgrade_value
    return upgrade_value


def _upgrade_summary(item: dict[str, Any]) -> str:
    upgrade = item.get("upgrade") or {}
    if not isinstance(upgrade, dict) or not upgrade:
        return ""
    labels = {
        "cost": "费用",
        "damage": "伤害",
        "block": "格挡",
        "hit_count": "次数",
        "cards_draw": "抽牌",
        "energy_gain": "能量",
        "hp_loss": "失去生命",
        "star_cost": "星费",
    }
    parts: list[str] = []
    for key, value in upgrade.items():
        if isinstance(value, (dict, list)):
            continue
        label = labels.get(key, key)
        base = item.get(key)
        upgraded = _apply_upgrade_value(base, value)
        if base is None:
            parts.append(f"{label}：{value}")
        else:
            parts.append(f"{label}：{base} → {upgraded}")
    return "；".join(parts)


def _upgrade_description(item: dict[str, Any]) -> str:
    upgraded = strip_sts2_markup(item.get("upgrade_description"))
    summary = _upgrade_summary(item)
    if upgraded and summary:
        return f"{upgraded}\n{summary}"
    return upgraded or summary


def _ai_section(key, ai):
    s = ai["starters"].get(key)
    if s:
        return "AI初始牌 · 全局", [
            ("持有率", f"{s['hold']:.1%}", "终局至少有一张"),
            ("升级率", f"{s['upgrade']:.1%}", ""),
            ("均持有", f"{s['mean']:.2f} 张", f"张数保留比 {s['retention']:.1%}"),
        ]
    counts = ai["cards"].get(key, [(0, 0)] * 3)
    return "AI选取率", [
        (act, f"{p/n:.1%}" if n else "—", "")
        for act, (p, n) in zip(("第一幕", "第二幕", "第三幕"), counts)
    ]


def _card_community_columns(stats: dict[str, Any]) -> list[tuple[str, str, str]]:
    def pct(value: object) -> str:
        try:
            return f"{float(value):.1f}%"
        except (TypeError, ValueError):
            return "—"

    by_mode = {
        row.get("label"): row for row in stats.get("player_breakdown") or []
        if isinstance(row, dict)
    }
    total = int(stats.get("sample_runs") or 0)
    detail = f"样本 {total:,}" if total else ""
    columns = [("总体", pct(stats.get("win_rate")), detail)]
    for key, name in (("SOLO", "单人"), ("P2", "双人")):
        row = by_mode.get(key, {})
        picks = int(row.get("picks") or 0)
        detail = f"样本 {picks:,}" if picks else ""
        columns.append((name, pct(row.get("win_rate")) if picks else "—", detail))
    overall = stats.get("all_ascension") or {}
    n = int(overall.get("picks") or 0)
    columns.append(("全难度", pct(overall.get("win_rate")), f"样本 {n:,}" if n else ""))
    return columns


def _character_panel(item, icon, ai):
    import math
    from PIL import ImageOps

    key = str(item["id"]).upper().split(".")[-1]
    data = ai["insights"]["characters"][key]
    accent = {
        "IRONCLAD": (255, 127, 91), "SILENT": (91, 222, 161),
        "DEFECT": (99, 203, 255), "REGENT": (255, 201, 89),
        "NECROBINDER": (201, 147, 255), "FOOL": (193, 226, 90),
    }.get(key, ACCENT)

    def tint(t):
        return tuple(round(b + (a-b)*t) for a, b in zip(accent, BG))

    img = Image.new("RGB", (W, 1050), BG)
    d = ImageDraw.Draw(img, "RGBA")

    def label(x, y, text, size=24, color=TEXT, anchor="lm"):
        d.text((x, y), str(text), font=_load_font(size), fill=color, anchor=anchor)

    for y in range(420):
        d.line((0, y, W, y), fill=tint(.17*(1-y/420)))
    d.rectangle((0, 0, W, 5), fill=accent)
    def art(raw, cx, cy, width, height):
        if not raw:
            return
        try:
            src = Image.open(io.BytesIO(raw)).convert("RGBA")
            src = ImageOps.contain(src.crop(src.getbbox()), (width, height), Image.Resampling.LANCZOS)
            img.paste(src, (cx-src.width//2, cy-src.height//2), src)
        except (OSError, ValueError):
            pass

    art(icon, 128, 166, 188, 258)
    label(250, 70, item.get("name", key), 43)
    label(252, 119, key, 21, accent)
    for i, (name, field) in enumerate(zip(("生命","金币","能量"), ("starting_hp","starting_gold","max_energy"))):
        x = 252 + i*107
        label(x, 174, name, 21, SUB)
        label(x, 209, item.get(field, "—"), 30)
    art(item.get("_relic_icon"), 278, 273, 54, 54)
    label(317, 273, "、".join(item.get("starting_relics") or []), 25, accent)
    desc = _description(item, "characters")
    for i, line in enumerate(_wrap_text(d, desc, _load_font(23), 602)[:3]):
        label(36, 328+i*31, line, 23)
    def point(i, r):
        a = i*math.pi/3
        return 842+r*math.sin(a), 212-r*math.cos(a)

    for r in range(27, 136, 27):
        d.polygon([point(i,r) for i in range(6)], outline=tint(.39), width=2)
    for i in range(6):
        d.line([point(i,0), point(i,135)], fill=tint(.35))
    points = [point(i,min(1,v)*135) for i, (_,v) in enumerate(data["axes"])]
    d.polygon(points, fill=(*accent, 75))
    d.line(points+[points[0]], fill=accent, width=8)
    for i, ((_,v), name) in enumerate(zip(data["axes"], ("抓牌","敲牌","战斗","消费","逃跑","嗑药"))):
        x,y = point(i, 171 if i%3 == 0 else 192)
        label(x,y-12,name,23,TEXT,"mm")
        label(x,y+14,f"{v:.0%}",23,accent,"mm")
        a,b = points[i]
        d.ellipse((a-5,b-5,a+5,b+5),fill=TEXT)

    d.line((36,422,1044,422), fill=tint(.32))
    label(36,455,"AI  /  A10",23,accent)
    for i, name in enumerate(("第一幕","第二幕","第三幕")):
        label(334+i*284,455,name,22,SUB,"mm")
    for j, (title, field) in enumerate((("抓牌率","acts"), ("敲牌率","rest"))):
        y = 499+j*44
        label(36,y,title,26)
        for i, row in enumerate(data[field]):
            x = 211+i*284
            v = row.get("smith_rate")
            if field == "acts" and row.get("screens"):
                v = row["picked"]/row["screens"]
            d.rounded_rectangle((x,y-7,x+153,y+7),7,fill=tint(.15))
            if v:
                d.rounded_rectangle((x,y-7,x+153*v,y+7),7,fill=accent)
            label(x+247,y,"—" if v is None else f"{v:.1%}",24,TEXT,"rm")

    for j, (title, key, field) in enumerate((
        ("休息回血","hp","heal_rate"),
        ("选择精英","elite","elite_rate"),
        ("选择商店","gold","shop_rate"),
    )):
        rows = data[key]
        y = 619+j*96
        label(36,y-16,title,25)
        label(36,y+17,"持有金币" if j==2 else "当前血量",20,SUB)
        for i, row in enumerate(rows):
            step = 840/len(rows)
            x = 208+i*step
            v = row.get(field)
            label(x+step/2,y-22,row["label"],21,SUB,"mm")
            fill = tint(.09+.91*(v or 0))
            d.rounded_rectangle((x+3,y-3,x+step-3,y+42),7,fill=fill)
            fg = BG if sum(a*b for a,b in zip(fill,(.3,.6,.1)))>124 else "white"
            label(x+step/2,y+18,"—" if v is None else f"{v:.0%}",25,fg,"mm")

    d.line((36,877,1044,877), fill=tint(.32))
    for i,(name,field,unit) in enumerate((
        ("场均进店","visits","次"), ("进店均耗","spend","金"), ("场均删牌","removes","次")
    )):
        x = 115+i*340
        y = 938
        if i == 0:
            d.rectangle((x-17,y-9,x+17,y+16),outline=accent,width=3)
            d.polygon([(x-16,y-19),(x+16,y-19),(x+23,y-6),(x-23,y-6)],fill=accent)
            d.rectangle((x-6,y,x+6,y+16),fill=accent)
        elif i == 1:
            for offset in (7,0,-7):
                d.ellipse((x-19,y+offset-10,x+19,y+offset+10),fill=BG,outline=accent,width=3)
        else:
            d.rounded_rectangle((x-15,y-20,x+15,y+20),4,outline=accent,width=3)
            d.line((x-8,y,x+8,y),fill=accent,width=4)
        label(x+43, y-16, f"{data[field]:g} {unit}", 31, accent)
        label(x+43, y+22, name, 22)
    label(540,1017,f"Spire Codex   ·   SpireNet {ai.get('version','')}   ·   {ai.get('updated','')} 北京时间",19,SUB,"mm")
    return _buf(img)


def render_sts2_detail(item: dict[str, Any], type_key: str, icon_bytes: bytes | None = None) -> bytes:
    if type_key in {"monsters","events","powers"}:
        return _encounter(item,type_key,icon_bytes)
    if type_key == "characters":
        snapshot = item.get("_spirenet") or load_snapshot()
        key = str(item.get("id") or "").upper().split(".")[-1]
        if snapshot.get("insights", {}).get("characters", {}).get(key):
            return _character_panel(item, icon_bytes, snapshot)

    type_label = STS2_ENTITY_TYPES.get(type_key, {}).get("label", type_key)
    name = str(item.get("name") or item.get("id") or "未知条目")
    ai = None
    meta_lines = [x for x in _format_meta(_local_meta(item), type_key) if x]
    winrate_lines = []
    sections = []
    if type_key in {"cards", "relics"}:
        stats = item.get("_sts2_winrate")
        if item.get("_sts2_winrate_error"):
            winrate_lines = ["胜率接口暂不可用。"]
        elif isinstance(stats, dict):
            title = f"社区胜率 · A{stats.get('ascension', 10)}"
            sections.append((title, _card_community_columns(stats)))
    if type_key in {"cards","relics","potions","characters"}:
        ai = item.get("_spirenet") or load_snapshot()
    if type_key == "cards":
        key = str(item.get("id") or "").upper().removeprefix("CARD.")
        sections.append(_ai_section(key, ai))
    elif type_key == "relics":
        section = relic_section(item, ai)
        if section and "先古" in section[0]:
            sections.append(section)
    if ai:
        key = str(item.get("id") or "").upper().split(".")[-1]
        info = ai.get("insights", {}).get(type_key, {}).get(key)
        sections.extend(metrics(type_key, info))
        if type_key=="potions" and info:
            sections[:2] = [_potion_rates(info), ("_bar",info)]
    accent = RARITY_COLORS.get(item.get("rarity_key"), {
        "monsters": "#FF9881", "events": "#E7BF80", "powers": "#C5A4FC",
        "potions": "#7DE1CA", "relics": "#FFD186",
    }.get(type_key, "#96C7FA"))
    card = type_key == "cards"
    art_w, art_h = ((356,304) if card else (210,210)) if icon_bytes else (0,0)
    x = PAD + art_w + 34 if art_w else PAD
    width = W - PAD - x
    lines = []
    td = ImageDraw.Draw(Image.new("RGB", (1, 1)))

    def add(text, size, color, gap=0):
        font = _load_font(size)
        for i, line in enumerate(_wrap_text(td, text, font, width)):
            lines.append((line, font, color, gap if i == 0 else 0))

    add(name, 41, accent)
    add(type_label + "    /    " + meta_lines.pop(0) if meta_lines else type_label, 23, TEXT, 6)
    for meta in meta_lines:
        add(meta, 21, SUB, 4)
    if card:
        add("普通效果", 22, accent, 14)
    add(_description(item, type_key), 25, TEXT, 4 if card else 14)
    upgrade = _upgrade_description(item)
    if upgrade:
        add("强化后", 22, "#7DE1AA", 12)
        add(upgrade, 24, TEXT, 3)
    keywords = item.get("keywords")
    if isinstance(keywords, list) and keywords:
        add("关键词   " + " / ".join(map(str,keywords[:8])), 20, SUB, 8)
    for error in winrate_lines:
        add(error, 22, SUB, 12)
    text_h = sum(font.size+10+gap for _,font,_,gap in lines)
    body_h = max(text_h, art_h)
    y = body_h + 76
    footer = y + 161*len(sections)
    img = Image.new("RGB", (W,footer+53), BG)
    draw = ImageDraw.Draw(img)
    _crest(draw,0,0,W,y,accent)
    if icon_bytes:
        from PIL import ImageOps
        try:
            raw = Image.open(io.BytesIO(icon_bytes)).convert("RGBA")
            raw = raw.crop(raw.getbbox())
            art = ImageOps.contain(raw,(art_w-16,art_h-16),Image.Resampling.LANCZOS)
            cx, cy = PAD+art_w//2, 36+body_h//2
            if card:
                w, h = art.width//2+5, art.height//2+5
                draw.rounded_rectangle((cx-w-5,cy-h-5,cx+w+5,cy+h+5),10,fill=BG,outline=SEP,width=3)
                draw.rectangle((cx-w,cy-h,cx+w,cy+h),outline=accent,width=3)
            else:
                for radius, ink in [(106,SEP),(101,accent),(94,SEP)]:
                    draw.ellipse((cx-radius,cy-radius,cx+radius,cy+radius),outline=ink,width=2)
            img.paste(art,(cx-art.width//2,cy-art.height//2),art)
        except (OSError,ValueError):
            pass
    by = 40+(body_h-text_h)//2
    for line, font, color, gap in lines:
        by += gap
        if line in ("普通效果","强化后"):
            draw.line((x+124,by+12,W-PAD,by+12),fill=SEP,width=2)
        draw.text((x,by+font.size//2),line,font=font,fill=color,anchor="lm")
        by += font.size+10
    for title, columns in sections:
        tag = timing(ai["cards"].get(key)) if title=="AI选取率" else ""
        if title=="_bar":
            _potion_bar(draw,y,columns)
        else:
            _metric_strip(draw, y, title, columns, accent, tag)
        y += 161
    source = "Spire Codex"
    if sections and ai:
        source += f"    /    SpireNet {ai.get('version','')}    ·    A10 普通    ·    {ai.get('updated','')} 北京时间    ·    — 无样本"
    draw.rectangle((0,footer,W,footer+53), fill=BG_HDR)
    draw.text((PAD,footer+26),source,font=_load_font(18),fill=SUB,anchor="lm")
    return _buf(img)


def render_sts2_detail_bundle(images: list[bytes], items=None, snapshot=None) -> bytes:
    party = party_items(items or [],snapshot or {})
    if party:
        return _compact_party(party,snapshot)
    opened = [Image.open(io.BytesIO(b)).convert("RGB") for b in images]
    if not opened:
        return _buf(Image.new("RGB",(W,120),BG))
    roles = (snapshot or {}).get("insights",{}).get("characters",{})
    roster = [(i["name"],roles[i["id"]]) for i in (items or [])
              if i.get("_sts2_type")=="characters" and i.get("id") in roles and i.get("name")]
    compare = len(roster)>1
    header = 160+len(roster)*66 if compare else 0
    width = max(im.width for im in opened)
    height = header + sum(im.height for im in opened)+12*(len(opened)-1)
    result = Image.new("RGB",(width,height),BG)
    d = ImageDraw.Draw(result)
    y = header
    if compare:
        _crest(d,0,0,width,132,"#F6CA84")
        d.text((32,57),"角色对比   /   A10",font=_load_font(32),anchor="lm",fill="#F6CA84")
        for i,label in enumerate(("抓牌","敲牌","战斗","消费","逃跑","嗑药")):
            d.text((274+i*141,113),label,font=_load_font(24),anchor="mm",fill=SUB)
        for j,(name,stats) in enumerate(roster):
            top = 170+66*j
            d.text((32,top),name,font=_load_font(25),anchor="lm",fill=TEXT)
            for i,(_,v) in enumerate(stats["axes"]):
                cx = 274+i*141
                tint = tuple(round(a+(b-a)*min(v,1)) for a,b in zip((31,37,57),(104,227,195)))
                d.rounded_rectangle((cx-67,top-29,cx+67,top+29),6,fill=tint)
                d.text((cx,top),f"{v:.0%}",font=_load_font(27),anchor="mm",fill=BG if v>.54 else TEXT)
    for im in opened:
        result.paste(im,((width-im.width)//2,y))
        y += im.height+12
    return _buf(result)


def render_sts2_list(
    items: list[dict[str, Any]],
    query: str,
    total: int,
    icon_map: dict[str, bytes | None] | None = None,
) -> bytes:
    row_h = 126
    img = Image.new("RGB", (W, 122 + len(items)*row_h + 76), BG)
    d = ImageDraw.Draw(img)
    d.rectangle((0,0,W,5), fill=ACCENT)
    title = _truncate_text(d, f"「{query}」", _load_font(35), 730)
    d.text((28,36), title, font=_load_font(35), fill=TEXT, anchor="lm")
    d.text((W-PAD,36), f"显示 {len(items)} / {total}", font=_load_font(23), fill=SUB, anchor="rm")
    d.text((PAD,85), "选择候选   /   发送「/选择 序号」继续查询", font=_load_font(24), fill="#FFD186", anchor="lm")
    y = 122
    for i, item in enumerate(items):
        color = RARITY_COLORS.get(item.get("rarity_key"), "#91CDDF")
        d.line((PAD,y,W-PAD,y), fill=SEP)
        d.text((60,y+60), str(i+1), font=_load_font(30), fill=color, anchor="mm")
        icon = (icon_map or {}).get(str(i))
        if icon:
            art = _fit_image(icon, 92, 108)
            img.paste(art, (98,y+9), art)
        name = str(item.get("name") or item.get("id") or "—")
        meta = "  ·  ".join(_display(item[k]) for k in ("_sts2_type_label","rarity","type","pool") if item.get(k))
        desc = " ".join(_description(item, item.get("_sts2_type", "")).split())
        for dy, text, size, ink in [(23,name,27,color),(61,meta,20,SUB),(95,desc,22,TEXT)]:
            f = _load_font(size)
            left = 214 if icon else 108
            d.text((left,y+dy), _truncate_text(d,text,f,W-left-PAD), font=f, fill=ink, anchor="lm")
        y += row_h
    d.rectangle((0,y,W,y+76), fill=BG_HDR)
    d.text((W//2,y+37), "例如：/选择 1", font=_load_font(25), fill="#FFD186", anchor="mm")
    return _buf(img)


def _metric_strip(draw, y, title, columns, accent, tag=""):
    draw.line((PAD,y,W-PAD,y), fill=SEP)
    draw.text((PAD,y+29), title, fill=accent, font=_load_font(23), anchor="lm")
    if tag:
        draw.text((W-PAD,y+29), tag, fill=accent, font=_load_font(22), anchor="rm")
    step = (W-2*PAD)//len(columns)
    for i,(label,value,note) in enumerate(columns):
        x = PAD+i*step
        if i:
            draw.line((x,y+56,x,y+136), fill=SEP)
        if str(value).endswith("%"):
            try:
                fraction = max(0, min(1, float(value[:-1])/100))
            except ValueError:
                fraction = None
            if fraction is not None:
                left, right = x+step//5, x+step-step//5
                draw.line((left,y+151,right,y+151), fill=SEP, width=8)
                if fraction:
                    draw.line((left,y+151,left+(right-left)*fraction,y+151), fill=accent, width=8)
        for dy,text,size,color in ((63,label,21,SUB),(98,value,30,TEXT),(131,note,18,SUB)):
            font = _load_font(size)
            text = _truncate_text(draw,str(text),font,step-12)
            draw.text((x+step//2,y+dy),text,font=font,fill=color,anchor="mm")


def render_sts2_overview() -> bytes:
    groups = [
        ("图鉴查询", "#FFD186", [
            ("/塔 战士", "角色档案、六维图、分幕表现与路线决策"),
            ("/塔 深渊浴场", "事件选项、社区点击占比与 AI 各阶段选择"),
            ("/塔 战士 奶龙", "多角色精简对照，单查角色查看完整档案"),
            ("/尖塔能力 触媒", "指定查询能力；/塔 触媒 优先显示卡牌"),
            ("/塔 愤怒 算盘", "空格分开，同时查最多 6 项，按输入顺序拼图"),
            ("/选择 1", "选中第一个候选，自动继续剩余查询"),
            ("/尖塔卡牌 愤怒", "限定类型：卡牌、遗物、药水、怪物、事件、能力、角色"),
            ("/尖塔胜率 算盘", "卡牌或遗物的社区胜率、样本及单人和双人统计"),
        ]),
        ("社区胜率榜", "#8BBEFF", [
            ("/从夯到拉 战士", "胜率降序，可换角色、通用、无色、诅咒、多人或遗物"),
            ("/从拉到夯 遗物", "胜率升序，范围同上"),
            ("/从夯到拉 涅奥", "指定先古，同时看六角色胜率和总体排行"),
        ]),
        ("AI 排行榜", "#7DE1CA", [
            ("/AI抓牌 奶龙 1", "愚者第一幕选取率，幕数可选 1、2、3，省略看全局"),
            ("/AI抓牌 无色抓牌 2", "第二幕无色奖励牌，出现至少 10 次才入榜"),
            ("/AI抓牌 无色", "商店购买率，范围可换遗物或药水，只计买得起时"),
            ("/AI抓牌 涅奥", "指定先古，同时看总体排行和六角色选取率"),
            ("/AI抓牌 先古", "合并所有先古的遗物，按选取率排名"),
            ("/AI从拉到夯 战士", "升序；降序用 /AI从夯到拉，简写 /AI抓牌"),
        ]),
        ("数据管理", SUB, [
            ("/尖塔刷新", "手动同步图鉴、社区统计和 AI 数据"),
            ("/塔 reset", "清空查询缓存和待选记录，保留图片和 AI 快照"),
        ]),
    ]
    height = 150 + sum(86+63*len(rows) for _,_,rows in groups)+68
    img = Image.new("RGB",(W,height),BG)
    d = ImageDraw.Draw(img)
    _crest(d,0,0,W,145,"#FFD186")
    d.text((40,35),"杀戮尖塔 2",font=_load_font(45),fill=TEXT)
    d.text((42,105),"发送 /塔 查看帮助   ·   /塔 名称 直接查询   ·   支持角色外号",font=_load_font(25),fill=SUB)
    y = 150
    for i,(title,color,rows) in enumerate(groups):
        d.rounded_rectangle((25,y,W-25,y+67),10,fill=BG_CARD)
        x,t = 68,y+33
        if i==0:
            for off in (-21,1):
                d.rectangle((x+off,t-15,x+off+20,t+16),outline=color,width=3)
                d.line((x+off+5,t-5,x+off+15,t-5),fill=color,width=2)
        elif i==1:
            for j,h in enumerate((16,36,26)):
                d.rectangle((x-20+j*15,t+17-h,x-11+j*15,t+17),fill=color)
        elif i==2:
            d.regular_polygon((x,t,22),6,outline=color,width=3)
            d.polygon([(x-14,t-4),(x+7,t-13),(x+10,t+11),(x-6,t+5)],fill=color)
        else:
            d.regular_polygon((x,t,21),8,fill=color)
            d.ellipse((x-10,t-10,x+10,t+10),fill=BG_CARD)
        d.text((116,t),title,font=_load_font(31),fill=color,anchor="lm")
        y += 76
        for cmd,desc in rows:
            d.text((38,y+25),cmd,font=_load_font(27),fill=color,anchor="lm")
            size = 25
            while size>18 and d.textlength(desc,font=_load_font(size))>696:
                size -= 1
            d.text((350,y+25),desc,font=_load_font(size),fill=TEXT,anchor="lm")
            y += 63
        y += 10
    d.text((38,y+21),"自动同步    /    社区每 12 小时    ·    SpireNet 每 6 小时",font=_load_font(23),fill=SUB,anchor="lm")
    return _buf(img)


def _event_breakdown(event_id, stages, rows):
    from collections import Counter
    occurrences = Counter(k for stage in stages.values() for k in stage["options"])
    clicks = Counter()
    for r in rows:
        key = r["option"]
        if event_id == "SLIPPERY_BRIDGE" and key.startswith("HOLD_ON_"):
            key = "HOLD_ON"
        if event_id == "THE_FUTURE_OF_POTIONS":
            key = key.removeprefix("POTION_").title()
        clicks[key] += r["chosen"]
    result = {}
    for stage in stages.values():
        keys = stage["options"]
        total = sum(clicks[k] for k in keys)
        if total and all(occurrences[k]==1 and k in clicks for k in keys):
            for k in keys:
                result[k] = clicks[k], total
    return result, {k:v for k,v in clicks.items() if k not in result}


def _community_line(count, total):
    return f"社区   {count/total:.1%}    ·    {count:,} / {total:,}"


def _event_rows(item, ai):
    import re
    from .sts2_spirenet import ROLES
    stages = ai.get("events", {}).get(item.get("id"), {})
    if item.get("id")=="ENDLESS_CONVEYOR" and "BELT_LOOP" in stages:
        stages = dict(stages)
        loop = stages["BELT_LOOP"]
        food, exits = {}, {}
        for k,v in loop["options"].items():
            (exits if k.startswith("LEAVE_") else food)[k] = v
        stages["BELT_LOOP"] = dict(loop,options=food)
        adjusted = {}
        for k,v in exits.items():
            counts = {r:(n,sum(e["counts"].get(r,(0,0))[0] for e in exits.values()))
                      for r,(n,_) in v["counts"].items()}
            adjusted[k] = dict(v,counts=counts)
        stages["EXIT"] = dict(label="离场方式 · 仅统计有记录的 AI 离场",options=adjusted)
    community, other_clicks = _event_breakdown(item.get("id"), stages, item.get("_event_stats", []))
    catalog = {}
    for page in [item] + (item.get("pages") or []):
        for opt in page.get("options") or []:
            if isinstance(opt, dict) and opt.get("id"):
                catalog.setdefault(opt["id"], opt)
    used = set()
    def options(group):
        for key, entry in group.items():
            info = catalog.get(key, {})
            title = info.get("title") or entry.get("title") or key
            yield ("choice",strip_sts2_markup(title))
            desc = info.get("description") or ""
            for sentence in re.split(r"(?<=。)|\n", desc):
                plain = strip_sts2_markup(sentence)
                if plain:
                    kind = "loss" if "[red]" in sentence else "gain" if "[green]" in sentence else "body"
                    yield (kind, plain)
            row = community.get(key)
            if row and key not in used:
                yield ("sample",_community_line(*row))
            used.add(key)
            counts = entry.get("counts")
            if counts:
                yield ("roles", [counts.get(r, (0,0)) for r in ROLES])
    if community or stages:
        yield ("hint", "A10   /   社区与 AI 均按本阶段选项点击数计算    ·    — 无样本")
    for stage in stages.values():
        yield ("stage",stage["label"])
        yield from options(stage["options"])
    if other_clicks:
        yield ("stage","跨阶段或未匹配记录 · 不计入阶段占比")
        for key,count in other_clicks.items():
            fallback = {"LOCKED":"未解锁","NO_OPTIONS":"无可选项","FIGHT":"战斗","CONTINUE":"继续",
                        "ENTER":"进入","CHOOSE_CARD_TYPE":"选择卡牌类型","LEAVE":"离开","GIVE_UP":"放弃",
                        "INNOCENT":"无罪","GUILTY":"有罪","DECIPHER":"解读"}
            name = catalog.get(key,{}).get("title") or fallback.get(key,key)
            yield ("sample",f"{name}    ·    社区 {count:,} 次")
    other = {k:{} for k in catalog if k not in used}
    if other:
        yield ("stage","其他选项" if stages else "事件选项")
        yield from options(other)


def _encounter(item, kind, icon):
    name = item.get("name") or item.get("id") or "未知"
    colors = dict(events="#F4CC83", monsters="#FF997A", powers="#CEACFF")
    accent = colors[kind]
    rows = []
    if kind == "events":
        rows.extend(("body",line) for line in _description(item,kind).splitlines() if line.strip())
        rows.extend(_event_rows(item,item.get("_spirenet") or load_snapshot()))
    elif kind == "monsters":
        intent_icons = {_display(k):v for k,v in item.get("_intent_icons",{}).items()}
        for line in _description(item,kind).splitlines():
            title, _, content = line.partition("：")
            if title=="行动模式":
                rows.extend([("stage",title),("intent",[
                    f"{i+1}   {step}" for i,step in enumerate(content.split(" → "))
                ])])
            else:
                rows.append(("choice",title))
                bits = []
                for bit in content.split(" · "):
                    if bit.startswith("意图 "):
                        bits.extend(bit[3:].split(" + "))
                    elif bit.startswith("伤害 "):
                        damage, _, count = bit[3:].partition(" x")
                        normal, sep, advanced = damage.partition("/进阶 ")
                        suffix = " × "+count if count else ""
                        bits.append("普通 "+normal+suffix)
                        if sep:
                            bits.append("进阶 "+advanced+suffix)
                    elif bit:
                        bits.append(bit)
                if bits:
                    rows.append(("intent",bits))
    else:
        rows.append(("stage","能力效果"))
        rows.append(("body",_description(item,kind)))
    measure = ImageDraw.Draw(Image.new("RGB",(1,1)))
    layout = []
    y = 254 if icon else 148
    for tag, value in rows:
        if tag == "roles":
            layout.append((y,tag,value,0))
            y += 98 if sum(n>0 for _,n in value)>1 else 53
        elif tag == "intent":
            x = 56
            for bit in value:
                for chunk in _wrap_text(measure,bit,_load_font(23),924):
                    w = int(measure.textlength(chunk,font=_load_font(23)))+(82 if intent_icons.get(chunk) else 32)
                    if x+w>W-36:
                        x = 56
                        y += 53
                    layout.append((y,tag,(chunk,x,w),23))
                    x += w+12
            y += 58
        else:
            size = dict(choice=28,stage=25,hint=20,sample=22).get(tag,24)
            y += dict(choice=16,stage=17,hint=20).get(tag,2)
            for line in _wrap_text(measure,value,_load_font(size),W-124):
                layout.append((y,tag,line,size))
                y += size+(30 if tag in ("choice","stage") else 12)
    img = Image.new("RGB",(W,y+78),BG)
    d = ImageDraw.Draw(img)
    def put(x,y,v,size,ink=TEXT,anchor="lm"):
        d.text((x,y),v,fill=ink,font=_load_font(size),anchor=anchor)
    _crest(d,0,0,W,(238 if icon else 134),accent)
    x = 48
    if icon:
        art = _fit_image(icon,220,208)
        img.paste(art,(42,18),art)
        x = 294
    put(x,95 if icon else 48,_truncate_text(d,str(name),_load_font(39),W-x-56),39,accent)
    meta = [STS2_ENTITY_TYPES[kind]["label"]] + _format_meta(_local_meta(item),kind)
    if kind=="events":
        meta = ["事件", item.get("epithet") or ""]
    put(x,153 if icon else 98,_truncate_text(d,"   /   ".join(filter(None,meta)),_load_font(23),W-x-52),23)
    for top,tag,line,size in layout:
        if tag=="roles":
            valid = [(name,n,t) for name,(n,t) in zip(("战士","猎手","机器人","储君","骨妹","愚者"),line) if t]
            if len(valid)==1:
                name,n,t = valid[0]
                put(60,top+17,f"AI   {name}   {n/t:.1%}   ·   {n}/{t}   其余角色无样本",22,"#90DBC4")
                continue
            put(56,top+42,"AI",23,"#90DBC4")
            for i, (role,(n,total)) in enumerate(zip(("战士","猎手","机器人","储君","骨妹","愚者"),line)):
                cx = 184+i*152
                put(cx,top+18,role,20,SUB,"mm")
                put(cx,top+49,f"{n/total:.0%}" if total else "—",26,"#8AE6CE" if total else DIM,"mm")
                put(cx,top+78,f"{n}/{total}" if total else "",18,SUB,"mm")
        elif tag=="intent":
            text,left,w = line
            ink = ("#FFAA8C" if text.startswith("进阶 ") else "#90D4FF" if text.startswith("格挡")
                   else "#A4E9AC" if text.startswith("治疗") else TEXT)
            d.rounded_rectangle((left,top,left+w,top+44),9,fill=BG_CARD)
            if intent_icons.get(text):
                art = _fit_image(intent_icons[text],42,42)
                img.paste(art,(left+8,top+1),art)
                left += 46
            put(left+16,top+21,text,23,ink)
        elif tag=="choice":
            d.rounded_rectangle((36,top-6,W-36,top+42),8,fill=BG_CARD)
            d.rectangle((36,top-6,41,top+42),fill=accent)
            put(60,top+17,line,size,accent)
        else:
            ink = {"gain":"#92E6B0","loss":"#FFA08C","stage":accent,"hint":SUB,"sample":"#9DC9FF"}.get(tag,TEXT)
            put(60,top+size//2,line,size,ink)
    source = "Spire Codex"
    if kind=="events" and any(tag=="roles" for _,tag,_,_ in layout):
        source += "    /    SpireNet   ·   A10 普通"
    put(48,y+38,source,19,SUB)
    return _buf(img)


def _crest(d,x,y,w,h,accent):
    from PIL import ImageColor
    rgb = ImageColor.getrgb(accent) if isinstance(accent,str) else accent
    for dy in range(h):
        t = .19*(1-dy/h)
        color = tuple(round(a*t+b*(1-t)) for a,b in zip(rgb,BG))
        d.line((x,y+dy,x+w-1,y+dy),fill=color)
    d.line((x+12,y+12,x+w-12,y+12),fill=accent,width=2)
    for a, sign in [(x+14,1),(x+w-14,-1)]:
        d.polygon([(a,y+8),(a+sign*24,y+12),(a,y+36)],fill=accent)
    for k in (-1,0,1):
        a = x+w//2+k*22
        d.polygon([(a-8,y+12),(a,y+4),(a+8,y+12),(a,y+20)],fill=accent)


def _potion_bar(d,y,info):
    counts = [info["used_normal"],info["used_elite"],info["used_boss"]]
    total = info["used"]
    d.text((PAD,y+12),"战斗用药分布",fill="#94E8CC",font=_load_font(24))
    left = PAD
    colors = ("#71D5B5","#F4C66A","#F28682")
    d.rounded_rectangle((PAD,y+57,W-PAD,y+79),7,fill=SEP)
    for i,(n,name,color) in enumerate(zip(counts,("普通战","精英战","首领战"),colors)):
        frac = n/total if total else 0
        if frac:
            right = min(W-PAD,left+round((W-2*PAD)*frac))
            if right>left:
                d.rectangle((left,y+57,right-1,y+79),fill=color)
            left = right
        text = f"{name}   {frac:.1%}   ·   {n} 次" if total else f"{name}   —"
        d.text((200+340*i,y+117),text,font=_load_font(23),anchor="mm",fill=color)


def _potion_rates(info):
    n = info["total_obtained"]
    gap = info["used"]+info["discarded"]+info["held_end"]-n
    note = f"   ·   三项合计比获得数{'多' if gap>0 else '少'} {abs(gap)} 瓶" if gap else ""
    return (f"药水去向   /   共获得 {n:,} 瓶"+note, [
        (label,f"{info[k]/n:.1%}" if n else "—",f"{info[k]:,} 瓶")
        for label,k in (("使用率","used"),("丢弃率","discarded"),("终局剩余率","held_end"))
    ])


def _compact_party(roster, snapshot):
    height = 268+len(roster)*164
    img = Image.new("RGB",(W,height),BG)
    d = ImageDraw.Draw(img)
    _crest(d,0,0,W,146,"#FFD085")
    def put(x,y,s,size=24,ink=TEXT,anchor="mm"):
        d.text((x,y),str(s),font=_load_font(size),fill=ink,anchor=anchor)
    put(34,62,"角色对比   /   A10",34,"#FFD085","lm")
    put(1044,62,"同列颜色越亮，比例越高",22,SUB,"rm")
    for j,name in enumerate(("抓牌","敲牌","战斗","消费","逃跑","嗑药")):
        put(254+j*145,127,name,25)
        vals = [stats["axes"][j][1] for _,stats in roster]
        for i,v in enumerate(vals):
            x,y = 254+j*145,182+i*82
            t = (v-min(vals))/max(.1,max(vals)-min(vals))
            color = tuple(round(a+t*(b-a)) for a,b in zip((50,49,85),(102,226,191)))
            d.rounded_rectangle((x-69,y-35,x+68,y+35),7,fill=color)
            put(x,y,f"{v:.1%}",27,BG if t>.52 else TEXT)
    mid = 154+len(roster)*82
    d.line((30,mid,W-30,mid),fill=SEP)
    for j,name in enumerate(("一幕抓牌","二幕抓牌","三幕抓牌","场均进店","进店均耗","场均删牌")):
        put(254+j*145,mid+41,name,22,SUB)
    for i,(role,stats) in enumerate(roster):
        y = mid+100+i*82
        put(30,182+i*82,role,25,"#FFDA97","lm")
        put(30,y,role,25,"#FFDA97","lm")
        rates = [f"{a['picked']/a['screens']:.1%}" if a.get("screens") else "—" for a in stats["acts"]]
        for j,value in enumerate(rates+[f"{stats['visits']:g}",f"{stats['spend']:g} 金",f"{stats['removes']:g}"]):
            put(254+j*145,y,value,24)
        d.line((30,y+40,W-30,y+40),fill=SEP)
    put(32,height-29,f"SpireNet   ·   {snapshot.get('version','')}   /   单独查询角色可看完整档案",20,SUB,"lm")
    return _buf(img)


def party_items(items, snapshot):
    from .sts2_spirenet import ROLES
    roles = snapshot.get("insights",{}).get("characters",{})
    names = dict(zip(ROLES,("战士","猎手","机器人","储君","骨妹","愚者")))
    ids = [str(i.get("id","")).lower() for i in items if i.get("_sts2_type")=="characters"]
    if len(ids)==len(items)>1 and all(k in names and k.upper() in roles for k in ids):
        return [(names[k],roles[k.upper()]) for k in sorted(ids,key=ROLES.index)]
    return []
