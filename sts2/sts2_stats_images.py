from __future__ import annotations

import io
from typing import Any

from .sts2_spirenet import load_snapshot, relic_section

from PIL import Image, ImageDraw, ImageOps

from .image_utils import _load_font, _open_icon, _truncate_text

W = 900
PAD = 28
BG = (18, 20, 28)
BG_HDR = (28, 32, 48)
ROW = (24, 28, 42)
TEXT = (225, 230, 242)
SUB = (156, 166, 188)
DIM = (100, 110, 135)
ACCENT = (214, 166, 76)
SEP = (48, 55, 78)
RANK_BAR = (91, 126, 171)


def _buf(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def _fmt_pct(value: object) -> str:
    if value is None:
        return "暂无"
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return str(value)


def _fmt_pick_rate(value: object) -> str:
    if value is None:
        return "选取 --"
    return f"选取 {_fmt_pct(value)}"


def _fmt_int(value: object) -> str:
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "0"


def _fmt_compact_int(value: object) -> str:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return "0"
    if num >= 1_000_000:
        return f"{num / 1_000_000:.1f}m"
    if num >= 100_000:
        return f"{num // 1000}k"
    if num >= 10_000:
        return f"{num / 1000:.1f}k"
    return f"{num:,}"


def render_sts2_winrate(
    *,
    item: dict[str, Any],
    type_label: str,
    stats: dict[str, Any],
) -> bytes:
    from .sts2_images import W as width, _card_community_columns, _metric_strip

    level = f"A{stats.get('ascension', 10)}"
    bands = [(f"社区胜率   /   {level}", _card_community_columns(stats))]
    extra = [
        ("胜局", _fmt_int(stats.get("wins")), "样本 " + _fmt_int(stats.get("sample_runs"))),
        ("出现率", _fmt_pct(stats.get("appearance_rate")), "总对局 " + _fmt_int(stats.get("community_total_runs"))),
    ]
    for row in stats.get("player_breakdown") or []:
        if not isinstance(row, dict):
            continue
        mode = {"SOLO":"单人","P2":"双人"}.get(row.get("label"))
        if mode:
            note = f"胜局 {_fmt_int(row.get('wins'))} / {_fmt_int(row.get('picks'))}"
            extra.append((mode+"选取率", _fmt_pct(row.get("pick_rate")), note))
    bands.append((level+"   /   对局统计", extra))
    if stats.get("entity_type") == "relics":
        section = relic_section(item, item.get("_spirenet") or load_snapshot())
        if section:
            bands.append(section)

    h = 114 + len(bands)*161 + 52
    img = Image.new("RGB", (width,h), BG)
    draw = ImageDraw.Draw(img)
    accent = "#FFD186" if type_label=="遗物" else "#96C7FA"
    from .sts2_images import _crest, _fit_image
    _crest(draw,0,0,width,114,accent)
    tx = 30
    if item.get("_win_icon"):
        art = _fit_image(item["_win_icon"],116,90)
        img.paste(art,(30,20),art)
        tx = 166
    name = str(item.get("name") or item.get("id") or "未知条目")
    font = _load_font(36)
    draw.text((tx,51),_truncate_text(draw,name,font,width-tx-32),font=font,fill=TEXT,anchor="lm")
    draw.text((tx,92),f"{type_label}   /   {item.get('id') or ''}",font=_load_font(20),fill=accent,anchor="lm")
    y = 114
    for title, cols in bands:
        _metric_strip(draw, y, title, cols, accent)
        y += 161
    draw.rectangle((0,y,width,h),fill=BG_HDR)
    source = "Spire Codex" + ("    /    SpireNet" if len(bands)>2 else "")
    draw.text((30,y+26),source,font=_load_font(19),fill=SUB,anchor="lm")
    return _buf(img)


# Keep rarity on the art and name; the percentage colour always denotes the tier.
RARITY_STYLES = {
    "common": ("普通", "#EBEFF8"),
    "uncommon": ("罕见", "#78B8FF"),
    "rare": ("稀有", "#FFD16B"),
    "basic": ("基础", "#C4C9D5"),
    "shop": ("商店", "#8ADBC4"),
    "ancient": ("先古", "#D9B6FF"),
}


def draw_rank_tile(image, draw, x, top, row, relic, small, note):
    step = 142
    cx = x + 68
    if row.get("icon"):
        try:
            with Image.open(io.BytesIO(row["icon"])) as art:
                if relic:
                    thumb = ImageOps.contain(art.convert("RGBA"), (60, 59))
                    image.paste(thumb, (cx + 18 - thumb.width // 2, top+12), thumb)
                else:
                    thumb = ImageOps.fit(art.convert("RGB"), (126, 65))
                    image.paste(thumb, (x+5, top+5))
        except (OSError, ValueError):
            pass
    rarity = str(row.get("rarity") or "").lower()
    badge, ink = RARITY_STYLES.get(rarity, ("", TEXT))
    badge = row.get("badge") or badge
    if not badge and rarity in {"普通", "罕见", "稀有", "基础", "先古", "商店"}:
        badge, ink = next(style for style in RARITY_STYLES.values() if style[0] == rarity)
    if badge:
        badge = _truncate_text(draw, badge, note, 78)
    if badge:
        right = x + 15 + int(draw.textlength(badge, font=note))
        draw.rounded_rectangle((x+4, top+4, right, top+28), 5, fill=ink, outline=BG)
        draw.text(((x+4+right)//2, top+16), badge, font=note, anchor="mm", fill=BG)
    title = _truncate_text(draw, row["name"], small, step-10)
    draw.text((cx, top+84), title, font=small, anchor="mm", fill=ink)

def render_sts2_card_power_table(
    *,
    title: str = "从夯到拉",
    character_label: str,
    rows: list[dict[str, Any]],
    ascension_label: str = "全难度",
    subtitle: str = "角色卡牌胜率排行",
    footnote: str = "数据来源：Spire Codex runs/metrics；按当前 bracket 统计",
    title_icon: bytes | None = None,
) -> bytes:
    tiers = [("夯", "#FF8876"), ("顶级", "#FFB776"), ("人上人", "#F4D480"),
             ("NPC", "#93D1BB"), ("拉完了", "#99B7E3")]
    rates = sorted((float(r.get("win_rate") or 0) for r in rows), reverse=True)
    bands = [[] for _ in tiers]
    for row in rows:
        pos = rates.index(float(row.get("win_rate") or 0))
        bands[pos * 5 // len(rows)].append(row)
    groups = [(t, g) for t, g in zip(tiers, bands) if g]
    if title == "从拉到夯":
        groups.reverse()
    relic = "遗物" in subtitle
    width = 1570
    height = 210 + sum(((len(g)+9)//10)*156 + 12 for _, g in groups)
    img = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(img)
    big, medium, small, note = map(_load_font, (34, 24, 19, 16))
    if title_icon:
        icon = _open_icon(title_icon, 48)
        img.paste(icon, (24, 12), icon)
    draw.text((86 if title_icon else 26,15), f"{title}  /  {character_label}  ·  社区胜率",font=big,fill=TEXT)
    draw.text((1544,40),f"{ascension_label}  ·  {len(rows)} 项",anchor="rm",font=medium,fill=ACCENT)
    pooled = subtitle=="先古遗物总体胜率"
    detail_label = "样本数" if pooled else "样本数 / 选取率"
    draw.text((26,72),f"{subtitle}    |    主数字为胜率，下方为{detail_label}    |    按本榜胜率名次每 20% 一档，同胜率同档",font=small,fill=SUB)
    if "runs/metrics" in footnote:
        footnote = "Spire Codex   ·   " + footnote.partition("；")[2]
    draw.text((24,height-60),_truncate_text(draw,footnote,small,width-48),font=small,fill=SUB)
    y = 118
    rank = 0
    for (name, color), group in groups:
        h = ((len(group)+9)//10)*156
        draw.rounded_rectangle((18,y,118,y+h-5),10,fill=color)
        draw.text((68,y+h//2),name,font=medium,anchor="mm",fill=BG)
        for i, row in enumerate(group):
            x, top = 128+i%10*142, y+i//10*156
            draw.rounded_rectangle((x,top,x+136,top+150),8,fill=BG_HDR)
            tile = dict(row, name=row.get("name") or row.get("id") or "—")
            if not tile.get("rarity"):
                tile["badge"] = str(row.get("group") or "").strip("【】")
            draw_rank_tile(img, draw, x, top, tile, relic, small, note)
            rank += 1
            draw.rounded_rectangle((x+96,top+4,x+132,top+26),4,fill=BG)
            draw.text((x+114,top+15),str(rank),font=note,anchor="mm",fill=TEXT)
            draw.text((x+68,top+111),_fmt_pct(row.get("win_rate")),font=small,anchor="mm",fill=color)
            detail = _fmt_compact_int(row.get("picks"))+("" if pooled else " / "+_fmt_pct(row.get("pick_rate")))
            draw.text((x+68,top+135),detail,font=note,anchor="mm",fill=SUB)
        y += h+12
    return _buf(img)


def render_sts2_power_table_bundle(images: list[bytes], *, direction: str = "vertical") -> bytes:
    opened: list[Image.Image] = []
    for data in images:
        try:
            opened.append(Image.open(io.BytesIO(data)).convert("RGB"))
        except Exception:
            continue
    if not opened:
        return _buf(Image.new("RGB", (W, 120), BG))
    gap = 10
    if direction == "grid":
        pairs = [opened[i:i+2] for i in range(0,len(opened),2)]
        width = max(sum(im.width for im in pair)+gap*(len(pair)-1) for pair in pairs)
        height = sum(max(im.height for im in pair)+gap for pair in pairs)-gap
        out = Image.new("RGB",(width,height),BG)
        y = 0
        for pair in pairs:
            x = 0
            for im in pair:
                out.paste(im,(x,y))
                x += im.width+gap
            y += max(im.height for im in pair)+gap
        return _buf(out)
    if direction == "horizontal":
        width = sum(img.width for img in opened) + gap * (len(opened) - 1)
        height = max(img.height for img in opened)
    else:
        width = max(img.width for img in opened)
        height = sum(img.height for img in opened) + gap * (len(opened) - 1)
    out = Image.new("RGB", (width, height), BG)
    x = 0
    y = 0
    for img in opened:
        if direction == "horizontal":
            out.paste(img, (x, (height - img.height) // 2))
            x += img.width + gap
        else:
            out.paste(img, ((width - img.width) // 2, y))
            y += img.height + gap
    return _buf(out)


def render_relic_comparison(scope, roles, specs, icons, descending, minimum, limit, *, portraits=None, ai=False):
    matrix = {}
    for spec in specs:
        for row in spec["rows"]:
            if row["win_rate"] is not None:
                matrix.setdefault(row["id"], {})[spec["character"]] = row

    def score(pair):
        rows = pair[1].values()
        return sum((100*r["wins"] if r.get("wins") is not None else float(r["win_rate"])*int(r["picks"])) for r in rows)/sum(int(r["picks"]) for r in rows)

    entries = sorted(matrix.items(), key=score, reverse=descending)[:limit]
    rates = [float(r["win_rate"]) for _, group in entries for r in group.values()]
    lo, hi = min(rates, default=0), max(rates, default=0)
    width = 1176
    shift = 58 if portraits else 0
    img = Image.new("RGB", (width, 226+shift+len(entries)*82), BG)
    d = ImageDraw.Draw(img)
    def text(x,y,v,size,color=TEXT,anchor="mm"):
        d.text((x,y),v,font=_load_font(size),fill=color,anchor=anchor)
    title = "从夯到拉" if descending else "从拉到夯"
    if portraits:
        for i, raw in enumerate(portraits):
            if raw:
                art = _open_icon(raw,56)
                img.paste(art,(428+i*130,118),art)
    text(26,42,f"{scope}遗物  /  {title}",36,"#FFD68A","lm")
    text(width-28,42,"A10  ·  AI 选取率" if ai else "A10  ·  单人社区胜率",24,SUB,"rm")
    text(26,92,"按总体排序    ·    越亮比例越高    ·    小字为样本量",22,SUB,"lm")
    text(30,144+shift,"遗物",24,TEXT,"lm")
    text(318,144+shift,"总体",23,"#FFD68A")
    for i, (_, name) in enumerate(roles):
        text(456+i*130,144+shift,name,23)
    for j, (eid, group) in enumerate(entries):
        y = 211+shift+j*82
        d.line((22,y-41,width-22,y-41),fill=SEP)
        text(24,y,str(j+1),19,SUB)
        if icons.get(eid):
            art = _open_icon(icons[eid],44)
            img.paste(art,(40,y-22),art)
        name = next(iter(group.values()))["name"]
        font = _load_font(22)
        text(86,y,_truncate_text(d,name,font,172),22,TEXT,"lm")
        text(318,y,f"{score((eid,group)):.1f}%",25,"#FFD68A")
        for i,(key,_) in enumerate(roles):
            x = 456+i*130
            row = group.get(key)
            if not row:
                text(x,y,"—",24,DIM)
                continue
            rate = float(row["win_rate"])
            t = (rate-lo)/(hi-lo) if hi>lo else .5
            color = tuple(round(a+(b-a)*t) for a,b in zip((51,47,82),(109,234,192)))
            if ai:
                color = tuple(round(a+(b-a)*t) for a,b in zip((70,43,110),(255,216,116)))
            ink = BG if t>.52 else "white"
            d.rounded_rectangle((x-62,y-38,x+62,y+37),8,fill=color)
            text(x,y-12,f"{rate:.1f}%",24,ink)
            text(x,y+16,_fmt_int(row["picks"]),19,ink)
    source = "SpireNet" if ai else "Spire Codex"
    text(26,img.height-27,f"{source}   ·   — 缺数据或少于 {minimum} 次   ·   显示 {len(entries)} / {len(matrix)} 件",21,SUB,"lm")
    return _buf(img)
