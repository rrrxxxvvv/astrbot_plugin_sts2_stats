"""SpireNet A10 normal runs. Publish only complete, validated six-role snapshots."""
import asyncio
import json
import os
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

from .sts2_insights import aggregate
from .paths import CONFIG_DIR, DATA_DIR

ROLES = ("ironclad", "silent", "defect", "regent", "necrobinder", "fool")
# Starting copies in the A10 decks (strike, defend); unique starters have one.
COPIES = dict(zip(ROLES, [(5, 4), (5, 5), (4, 4), (4, 4), (4, 4), (5, 4)]))
BASE = "https://spirenet.dev/data/"
CACHE = DATA_DIR / "spirenet.json"
SEED = CONFIG_DIR / "sts2_spirenet.json"
MIN_COLORLESS_OFFERS = 10


def _merge_relics(report, shop, ancients, role):
    # Only shops and ancient choices have comparable opportunity counts.
    seen = set()
    for row in report["relics"]:
        for pool, p, n in ((shop, row["shop_bought"], row["shop_afford_offered"]),
                           (ancients, row["anc_picked"], row["anc_offered"])):
            if not 0 <= p <= n:
                raise ValueError(row["id"])
            if not n:
                continue
            source = row["ancient_id"].lower() if pool is ancients else "shop"
            seen.add(source)
            item = pool.setdefault(row["id"], dict(
                name=row["zh"], rarity=row["rarity"], source=source,
                badge=row["ancient_zh"] if pool is ancients else None,
                picked=0, offered=0,
            ))
            if item["source"] != source:
                raise ValueError(f"Conflicting sources: {row['id']}")
            item["picked"] += p
            item["offered"] += n
            if pool is ancients:
                counts = item.setdefault("by_role", {}).setdefault(role, [0, 0])
                counts[0] += p
                counts[1] += n
    if not {"shop", "neow"} <= seen or len(seen) < 3:
        raise ValueError("Incomplete relic report")


def event_choices(reports):
    events = {}
    for role, report in reports.items():
        for event in report.get("events", []):
            stages = events.setdefault(event["id"], {})
            for stage in event.get("stages", []):
                group = stages.setdefault(stage["id"], dict(label=stage["label"], options={}))
                for option in stage["options"]:
                    key = option["key"].split(".")[-1].split(":")[-1]
                    entry = group["options"].setdefault(key, dict(title=option["zh"], counts={}))
                    entry["counts"][role] = [option["clicks"], stage["stage_clicks"]]
    return events


def build_snapshot(version, reports):
    cards, roles, starters = {}, {}, {}
    colorless, shop, ancients = {}, {}, {}
    for role in ROLES:
        report = reports[role]
        info = report["kpis"]
        games = info["n_games"]
        if info["role"].lower() != role or games <= 0 or info.get("is_dread"):
            raise ValueError(f"Invalid A10 report: {role}")
        pool = roles[role] = {}
        _merge_relics(report, shop, ancients, role)
        has_shop = False
        for row in report["cards"]:
            key = row["id"]
            # Shop decisions are independent of card rewards, including shop-only cards.
            if row["pool"] == "COLORLESS_CARD_POOL":
                bought, affordable = row["shop_bought"], row["shop_afford_offered"]
                if not 0 <= bought <= affordable:
                    raise ValueError(f"Invalid shop counts: {key}")
                item = colorless.setdefault(key, dict(
                    name=row["zh"], rarity=row.get("rarity"), picked=0, offered=0,
                ))
                item["picked"] += bought
                item["offered"] += affordable
                has_shop |= affordable > 0
            own = row["pool"] == role.upper() + "_CARD_POOL"
            if own and row["is_basic"]:
                strikes, defends = COPIES[role]
                count = strikes if key.startswith("STRIKE_") else defends if key.startswith("DEFEND_") else 1
                mean = row["deck_copies"] / games
                starters[key] = dict(role=role, name=row["zh"], mean=mean, hold=row["deck_hold_rate"],
                                     retention=mean / count, upgrade=row["upgrade_rate"])
                continue
            pairs = list(zip(row["act_picked"], row["act_offered"], strict=True))
            if len(pairs) != 3 or not all(0 <= p <= n for p, n in pairs):
                raise ValueError(key)
            if not any(n for _, n in pairs):
                continue
            total = cards.setdefault(key, [[0, 0] for _ in range(3)])
            for dest, (picked, offered) in zip(total, pairs):
                dest[0] += picked
                dest[1] += offered
            if own:
                pool[key] = dict(name=row["zh"], counts=pairs, rarity=row.get("rarity"))
        if not has_shop:
            raise ValueError(f"Missing colorless shop data: {role}")
        if len(pool) < 40 or sum(s["role"] == role for s in starters.values()) < 3:
            raise ValueError(f"Incomplete report: {role}")
    return dict(events=event_choices(reports), insights=aggregate(reports), version=version, cards=cards, roles=roles, starters=starters,
                colorless=colorless, shop=shop, ancients=ancients,
                updated=datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M"))


def save_snapshot(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as tmp:
        try:
            json.dump(data, tmp, ensure_ascii=False, allow_nan=False)
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            tmp.close()
            Path(tmp.name).unlink(missing_ok=True)


def load_snapshot():
    legacy = None
    for path in (CACHE, SEED):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["cards"] and data["starters"] and all(data["roles"][k] for k in ROLES):
                if (all(x.get("by_role") for x in data.get("ancients", {}).values()) and data.get("events") and data.get("insights") and all("问号" in dict(data["insights"]["characters"][role.upper()]["axes"]) for role in ROLES)
                        and data.get("colorless") and data.get("shop") and data.get("ancients")
                        and all("offered" in c and "picked" in c for c in data["colorless"].values())):
                    return data
                legacy = legacy or data
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return legacy or dict(cards={}, starters={}, roles={}, version="暂无", updated="—")


class SpireNet:
    def __init__(self):
        self.data = load_snapshot()
        self.lock = asyncio.Lock()

    async def refresh(self, session):
        async with self.lock:
            sem = asyncio.Semaphore(3)

            async def get(path):
                async with sem, session.get(BASE + path, timeout=60) as resp:
                    resp.raise_for_status()
                    return await resp.json(content_type=None)

            index = await get("data/versions.json")
            version = index["default_version"]
            folder = next(v["data_dir"] for v in index["versions"] if v["id"] == version)
            reports = await asyncio.gather(*(get(f"{folder}/{role}.json") for role in ROLES))
            data = build_snapshot(version, dict(zip(ROLES, reports)))
            await asyncio.to_thread(save_snapshot, CACHE, data)
            self.data = data
            return data


def relic_section(item, data):
    key = str(item.get("id") or "").upper().removeprefix("RELIC.")
    for pool in ("ancients", "shop"):
        row = data.get(pool, {}).get(key)
        if not row or not row.get("offered"):
            continue
        p, n = row["picked"], row["offered"]
        if pool == "shop":
            title = "AI 商店购买率 · 六角色 A10"
            labels = ("购买率", "买下", "买得起")
        else:
            title = f"AI 先古选取率 · {row.get('badge') or '先古'} · 六角色 A10"
            labels = ("选取率", "选中", "提供")
        return title, [(labels[0], f"{p/n:.1%}", ""), (labels[1], f"{p:,} 次", ""),
                       (labels[2], f"{n:,} 次", "")]
    return None


def ranking(data, role, act, descending, source=None):
    rows = []
    if role == "potions":
        for key, item in data.get("insights", {}).get(role, {}).items():
            p, n = item["shop_bought"], item["shop_afford_offered"]
            if n:
                rows.append(dict(id=key, name=item["name"], rarity=item["rarity"],
                                 picked=p, offered=n, rate=p/n, source="potion"))
        rows.sort(key=lambda row: (row["rate"], row["offered"]), reverse=descending)
        return rows, []
    if role in ("shop", "ancients", "colorless"):
        if act:
            raise ValueError("Shop and ancient data have no per-act decision counts")
        for key, item in data.get(role, {}).items():
            if source and item.get("source") != source:
                continue
            if item.get("offered"):
                rows.append(dict(id=key, rate=item["picked"] / item["offered"], **item))
        rows.sort(key=lambda row: (row["rate"], row["offered"]), reverse=descending)
        return rows, []

    reward = role == "colorless_pick"
    pool = data.get("colorless", {}) if reward else data["roles"].get(role, {})
    for key, card in pool.items():
        counts = data["cards"].get(key) if reward else card["counts"]
        if not counts:
            continue
        if act:
            picked, offered = counts[act - 1]
        else:
            picked, offered = map(sum, zip(*counts))
        if offered >= (MIN_COLORLESS_OFFERS if reward else 1):
            rows.append(dict(id=key, name=card["name"], rarity=card.get("rarity"), rate=picked / offered,
                             picked=picked, offered=offered))
    rows.sort(key=lambda row: (row["rate"], row["offered"]), reverse=descending)
    starters = [dict(id=k, rarity="Basic", **v) for k, v in data["starters"].items() if v["role"] == role]
    starters.sort(key=lambda row: row["retention"], reverse=True)
    return rows, starters
