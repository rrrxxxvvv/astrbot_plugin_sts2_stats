from __future__ import annotations

import io
from typing import Any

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


def _tier(score: object) -> str:
    try:
        s = float(score)
    except (TypeError, ValueError):
        return "?"
    if s >= 90:
        return "S"
    if s >= 75:
        return "A"
    if s >= 60:
        return "B"
    if s >= 45:
        return "C"
    if s >= 30:
        return "D"
    return "F"


def render_sts2_winrate(
    *,
    item: dict[str, Any],
    type_label: str,
    stats: dict[str, Any],
) -> bytes:
    f_t = _load_font(30)
    f_b = _load_font(24)
    f_m = _load_font(20)
    f_s = _load_font(17)
    all_stats = stats.get("all_ascension") or {}
    rows = [
        ("A10 样本", _fmt_int(stats.get("sample_runs")), "包含该条目的 A10 对局数"),
        ("A10 胜率", _fmt_pct(stats.get("win_rate")), f"胜局 {_fmt_int(stats.get('wins'))}"),
        ("A10 评分", f"{stats.get('score', '暂无')} / {_tier(stats.get('score'))}", "Codex Score · A10"),
        ("A10 出现率", _fmt_pct(stats.get("appearance_rate")), f"总 A10 对局 {_fmt_int(stats.get('community_total_runs'))}"),
        ("全难度评分", f"{all_stats.get('score', '暂无')} / {_tier(all_stats.get('score'))}", f"全难度胜率 {_fmt_pct(all_stats.get('win_rate'))}"),
    ]
    for row in stats.get("player_breakdown") or []:
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or "")
        if label not in {"SOLO", "P2"}:
            continue
        rows.append((
            f"A10 {label}",
            _fmt_pct(row.get("win_rate")),
            f"{_fmt_int(row.get('wins'))}/{_fmt_int(row.get('picks'))} · 选取 {_fmt_pct(row.get('pick_rate'))}",
        ))
    h = 140 + len(rows) * 38 + 34
    img = Image.new("RGB", (W, h), BG)
    draw = ImageDraw.Draw(img)

    draw.rectangle([(0, 0), (W, 86)], fill=BG_HDR)
    draw.rectangle([(0, 0), (7, 86)], fill=ACCENT)
    name = str(item.get("name") or item.get("id") or "未知条目")
    draw.text((PAD, 12), _truncate_text(draw, name, f_t, W - PAD * 2), fill=TEXT, font=f_t)
    draw.text(
        (PAD, 52),
        f"尖塔{type_label}胜率 · 默认 A{stats.get('ascension', 10)}",
        fill=SUB,
        font=f_s,
    )

    y = 104
    label_w = 150
    for i, (label, value, note) in enumerate(rows):
        draw.rectangle([(0, y), (W, y + 38)], fill=BG if i % 2 == 0 else ROW)
        draw.text((PAD, y + 8), label, fill=SUB, font=f_s)
        draw.text((PAD + label_w, y + 5), value, fill=TEXT if i != 1 else ACCENT, font=f_b)
        draw.text((PAD + 360, y + 10), _truncate_text(draw, note, f_s, W - PAD - 360), fill=DIM, font=f_s)
        draw.line([(PAD, y + 37), (W - PAD, y + 37)], fill=SEP)
        y += 38

    draw.rectangle([(0, h - 34), (W, h)], fill=BG_HDR)
    draw.text((PAD, h - 25), "数据来源：Spire Codex runs/metrics；玩家数使用 solo:a10/2p:a10", fill=DIM, font=f_s)
    draw.rectangle([(0, 0), (W - 1, h - 1)], outline=SEP, width=2)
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
    draw.text((26,72),f"{subtitle}    |    主数字为胜率，下方为样本数 / 选取率    |    按本榜胜率名次每 20% 一档，同胜率同档",font=small,fill=SUB)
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
            detail = _fmt_compact_int(row.get("picks"))+" / "+_fmt_pct(row.get("pick_rate"))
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
