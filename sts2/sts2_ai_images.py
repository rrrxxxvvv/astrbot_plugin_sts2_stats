import io

from PIL import Image, ImageDraw, ImageOps

from .sts2_spirenet import MIN_COLORLESS_OFFERS

from .sts2_stats_images import ACCENT, BG, BG_HDR, SUB, TEXT, _buf, _load_font, _truncate_text

# Keep rarity on the art and name; the percentage colour always denotes the tier.
RARITY_STYLES = {
    "common": ("普通", "#EBEFF8"),
    "uncommon": ("罕见", "#78B8FF"),
    "rare": ("稀有", "#FFD16B"),
    "basic": ("基础", "#C4C9D5"),
    "shop": ("商店", "#8ADBC4"),
    "ancient": ("先古", "#D9B6FF"),
}


def render_ai_table(label, act, descending, rows, starters, data, *, colorless_shop=False):
    """A variable number of rows per tier, with one independent starter strip."""
    tiers = [("夯", "#FF8876"), ("顶级", "#FFB776"), ("人上人", "#F4D480"),
             ("NPC", "#93D1BB"), ("拉完了", "#99B7E3")]
    groups = [[] for _ in tiers]
    for row in rows:
        index = sum(row["rate"] < threshold for threshold in (.8, .6, .4, .2))
        groups[index].append(row)
    bands = [(name, color, group) for (name, color), group in zip(tiers, groups) if group]
    if not descending:
        bands.reverse()
    if starters:
        bands.append(("初始", "#CAB5EA", starters))
    relic = bool(rows and rows[0].get("source"))
    shop = colorless_shop or (relic and rows[0]["source"] == "shop")

    cols, step, row_h, left = 10, 142, 156, 128
    width = left + cols * step + 22
    height = 118 + sum(((len(group) + cols - 1) // cols) * row_h + 12
                       for _, _, group in bands) + 80
    image = Image.new("RGB", (width, height), BG)
    draw = ImageDraw.Draw(image)
    big, medium, small, note = map(_load_font, (34, 24, 19, 16))
    title = "AI从夯到拉" if descending else "AI从拉到夯"
    scope = f"第{act}幕" if act else "全三幕"
    metric = "选取率  ·  选取 / 出现"
    unit = "张"
    if relic or colorless_shop:
        scope = "六角色合计"
        unit = "件" if relic else "张"
        metric = "购买 / 买得起的上架次数" if shop else "选中 / 先古提供次数"
    draw.text((26, 15), f"{title}  /  {label}  ·  {scope}", font=big, fill=TEXT)
    draw.text((width-26, 40), f"A10 单人  ·  {len(rows)} {unit}", anchor="rm", font=medium, fill=ACCENT)
    draw.text((26, 72), f"{metric}     |     夯 ≥80%     顶级 ≥60%     人上人 ≥40%     NPC ≥20%     拉完了 <20%     |     无样本不参与排名",
              font=small, fill=SUB)
    y = 118
    for name, color, group in bands:
        band_h = ((len(group) + cols - 1) // cols) * row_h
        draw.rounded_rectangle((18, y, left-10, y+band_h-5), 10, fill=color)
        draw.text((68, y+band_h//2), name, font=medium, anchor="mm", fill=BG)
        for i, row in enumerate(group):
            x = left + i % cols * step
            top = y + i // cols * row_h
            cx = x + (step - 6) // 2
            draw.rounded_rectangle((x, top, x+step-6, top+row_h-6), 8, fill=BG_HDR)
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
            if badge:
                right = x + 15 + int(draw.textlength(badge, font=note))
                draw.rounded_rectangle((x+4, top+4, right, top+28), 5, fill=ink, outline=BG)
                draw.text(((x+4+right)//2, top+16), badge, font=note, anchor="mm", fill=BG)
            title = _truncate_text(draw, row["name"], small, step-10)
            draw.text((cx, top+84), title, font=small, anchor="mm", fill=ink)
            if name == "初始":
                main = f"保留 {row['retention']:.1%}"
                detail = f"升级 {row['upgrade']:.1%}"
            else:
                main = f"{row['rate']:.1%}"
                detail = f"{row['picked']} / {row['offered']}"
            draw.text((cx, top+111), main, font=small, anchor="mm", fill=color)
            few = not starters and row["offered"] < 10
            draw.text((cx, top+135), detail, font=note, anchor="mm", fill="#FFB776" if few else SUB)
        y += band_h + 12
    if starters:
        footer = "初始按全局张数保留比降序排列（终局总张数 / 初始总张数，含复制及变牌），不参加分幕选取排名。"
    elif colorless_shop:
        footer = "无色牌仅统计商店中买得起的上架次数，不含抓牌奖励。查看奖励选取率：/AI抓牌 无色抓牌 [幕]"
    elif shop:
        footer = "仅统计商店中买得起的遗物，不含掉落和先古奖励。购买率不代表所有途径的获取率。"
    elif relic:
        footer = "角标标注先古来源。合并六角色的选择机会，不含商店购买及其他途径获得的遗物。"
    else:
        footer = f"无色牌合并六角色的奖励选取与出现次数，不含商店。当前范围内出现不足 {MIN_COLORLESS_OFFERS} 次的牌不排名。"
    if not starters and any(r["offered"] < 10 for r in rows):
        footer += "  橙色计数：样本不足 10 次。"
    draw.text((24, y), footer, font=small, fill=SUB)
    draw.text((24, y+32), f"SpireNet  ·  {data['version']}  ·  同步 {data['updated']} 北京时间     /     图标 Spire Codex", font=note, fill=SUB)
    return _buf(image)
