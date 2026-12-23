"""Aggregate counts before computing six-role rates."""
from collections import Counter


def aggregate(reports):
    data = {k: {} for k in ("cards", "potions", "relics", "characters")}
    for role, report in reports.items():
        for kind in ("cards", "potions", "relics"):
            for row in report[kind]:
                x = data[kind].setdefault(row["id"], Counter())
                for key in ("shop_bought", "shop_afford_offered", "shop_offered",
                            "hand_turns", "play_turns", "used", "used_normal", "used_elite",
                            "used_boss", "discarded", "held_end", "total_obtained"):
                    x[key] += row.get(key, 0)
                if row.get("shop_avg_price") is not None:
                    x["gold"] += row["shop_avg_price"] * row["shop_offered"]
                    x["prices"] += row["shop_offered"]
                if kind == "potions":
                    x["name"], x["rarity"] = row["zh"], row["rarity"]
        for row in report["rest_site"]["smith_cards"]:
            x = data["cards"].setdefault(row["id"], Counter())
            x["smith"] += row["picked"]
            x["eligible"] += row["offered"]
        data["characters"][role.upper()] = strategy(report)
    return data


def strategy(r):
    rest, path = r["rest_site"], r["pathing"]
    shop = r["shop"]["clean"]
    acts = r["card_rhythm"]["by_act"]
    def ratio(rows, k, n):
        return sum(x[k] for x in rows) / sum(x[n] for x in rows)
    axes = [("抓牌", ratio(acts, "picked", "screens")),
            ("升级", rest["smith_rate"]),
            ("精英", ratio(path["elite_by_hp"], "chose_elite", "n")),
            ("商店", ratio(path["shop_by_gold"], "chose_shop", "n")),
            ("问号", next(r["chosen"]/r["offered"] for r in path["node_prefs"] if r["type"]=="Unknown")),
            ("用药", ratio(r["potions"], "used", "total_obtained"))]
    return dict(axes=axes, acts=acts, rest=rest["by_act"], hp=rest["hp_buckets"],
                elite=path["elite_by_hp"], gold=path["shop_by_gold"],
                visits=shop["visits_per_game"], spend=shop["avg_spend"],
                removes=r["shop"]["removals_per_game"])


def timing(counts):
    if not counts or min(n for p,n in counts) < 10:
        return ""
    a,b,c = [p/n for p,n in counts]
    if min(a,b,c) >= .6: return "全程高选"
    if max(a,b,c) <= .15: return "全程低选"
    if b >= max(a,c)+.2: return "中期需求"
    if a-c >= .25: return "前期偏好"
    if c-a >= .25: return "后期偏好"
    if max(a,b,c)-min(a,b,c) <= .1: return "稳定抓取"
    return ""


def metrics(kind, x):
    if not x:
        return
    def rate(label, p, n):
        a,b = x.get(p,0),x.get(n,0)
        return label, f"{a/b:.1%}" if b else "—", f"{a:,} / {b:,}" if b else ""
    if kind == "cards" and (x.get("eligible") or x.get("hand_turns")):
        yield "AI 篝火与出牌", [rate("升级优先率","smith","eligible"),
                            rate("在手打出率","play_turns","hand_turns")]
    if kind == "potions":
        yield "AI 药水去向", [(k,str(x[v]),"次") for k,v in zip(
            ["获得","使用","丢弃","终局剩余"],["total_obtained","used","discarded","held_end"])]
        yield "使用场合 · 占使用次数", [rate(k,v,"used") for k,v in zip(
            ["普通战","精英战","Boss 战"],["used_normal","used_elite","used_boss"])]

    if kind == "characters":
        for k,field,title in [("acts","skip_rate","分幕跳过选牌率"),("rest","smith_rate","分幕篝火升级率"),
                              ("hp","heal_rate","按血量 · 休息回血率"),("elite","elite_rate","按血量 · 精英路线选择率"),
                              ("gold","shop_rate","按持有金币 · 商店路线选择率")]:
            yield title, [(r["label"], f"{r[field]:.1%}" if r.get(field)!=None else "—","") for r in x[k]]
        return
    if x.get("shop_offered"):
        price=x["gold"]/x["prices"] if x.get("prices") else None
        yield "AI 商店购买率 · 全三幕", [
            ("购买率",rate("", "shop_bought","shop_afford_offered")[1],"买下 / 买得起"),
            ("买下",f"{x['shop_bought']:,} 次",""),
            ("买得起",f"{x['shop_afford_offered']:,} 次",""),
            ("平均标价",f"{price:.1f} 金" if price else "—","非成交价")]


def radar(draw,x,y,font):
    import math
    draw.rounded_rectangle((32,y+8,1048,y+382),16,fill="#241D39")
    names = {"升级":"敲牌", "精英":"战斗", "选精英":"战斗",
             "商店":"消费", "逛商店":"消费", "问号":"逃跑", "用药":"嗑药"}
    axes = [(names.get(k, k), v) for k, v in x["axes"]]
    def pt(i,r):
        a=i*math.pi/3
        return (282+r*math.sin(a),y+195-r*math.cos(a))
    for r in range(25,126,25):
        draw.polygon([pt(i,r) for i in range(6)],outline="#795D93",width=2)
    for i in range(6):
        draw.line([pt(i,0),pt(i,125)],fill="#795D93")
    points=[pt(i,v*125) for i,(_,v) in enumerate(axes)]
    draw.line(points+[points[0]],fill="#FFDC74",width=4)
    for i,(name,v) in enumerate(axes):
        cx,cy=pt(i,162)
        draw.text((cx,cy-10),name,font=font(18),anchor="mm",fill="white")
        draw.text((cx,cy+10),f"{v:.0%}",font=font(19),anchor="mm",fill="#FFDC74")
        a,b=points[i]
        draw.ellipse((a-5,b-5,a+5,b+5),fill="#FFDC74")
    draw.text((530,y+42),"AI 运营倾向   /   A10",font=font(30),fill="#FFDC74")
    for i,line in enumerate(["每圈 20% · 路线按可选时的选择率",
            "敲牌按篝火行动，嗑药按获得数",
            f"每局进店 {x['visits']} 次 · 删牌 {x['removes']} 次",
            f"每次进店平均消费 {x['spend']} 金"]):
        draw.text((530,y+118+i*50),line,font=font(21),fill="#E1D7F4")
