"""Offline integration checks; no AstrBot installation or network required."""
import asyncio
import importlib
import io
import json
import logging
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
pkg = types.ModuleType("standalone_plugin")
pkg.__path__ = [str(ROOT)]
sys.modules[pkg.__name__] = pkg
handlers = []


def command(*args, **kwargs):
    def decorate(func):
        handlers.append(func)
        return func
    return decorate


class Star:
    def __init__(self, context):
        self.context = context


for name in ("astrbot", "astrbot.api", "astrbot.api.event", "astrbot.api.star", "astrbot.api.message_components"):
    sys.modules[name] = types.ModuleType(name)
api = sys.modules["astrbot.api"]
api.logger = logging.getLogger("tests")
api.AstrBotConfig = dict
sys.modules["astrbot.api.event"].filter = types.SimpleNamespace(command=command, regex=command)
sys.modules["astrbot.api.event"].AstrMessageEvent = object
sys.modules["astrbot.api.star"].Star = Star
sys.modules["astrbot.api.star"].Context = object
main = importlib.import_module("standalone_plugin.main")
client_module = importlib.import_module("standalone_plugin.sts2.sts2_client")
images = importlib.import_module("standalone_plugin.sts2.sts2_images")
stats_images = importlib.import_module("standalone_plugin.sts2.sts2_stats_images")


class Event:
    unified_msg_origin = "group:test"
    message_str = ""

    def get_sender_id(self):
        return "user"

    def plain_result(self, text):
        return text

    def chain_result(self, parts):
        return parts[0]


class StandaloneTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name) / "cache.json"
        p = patch.object(client_module, "STS2_CACHE_FILE", self.cache)
        p.start()
        self.addCleanup(p.stop)
        self.plugin = main.Sts2StatsPlugin(None, {})

    def test_entrypoint_owns_handlers(self):
        self.assertGreaterEqual(len(handlers), 16)
        self.assertTrue(all(h.__module__ == main.__name__ for h in handlers))
        self.assertIsInstance(self.plugin, Star)
        self.assertNotIn("matplotlib", sys.modules)

    async def test_config_and_lifecycle(self):
        self.plugin.config = {"SlaySpire": {"sts2_cache_ttl_hours": 3}}
        client = self.plugin._sts2_client()
        self.assertEqual(client.ttl_seconds, 10800)
        session = await client._get_session()
        self.plugin._sts2_pending_choices["test"] = {}
        await self.plugin.terminate()
        self.assertTrue(session.closed)
        self.assertFalse(self.plugin._sts2_pending_choices)
        self.assertEqual(main.DATA_DIR.name, "astrbot_plugin_sts2_stats")

    async def test_default_cache_and_search_priority(self):
        client = self.plugin._sts2_client()
        self.assertEqual(client.ttl_seconds, 120 * 3600)
        client.fetch_list = AsyncMock(side_effect=lambda key: [{"id": "ANGER", "name": "愤怒"}] if key in {"cards", "powers"} else [])
        item, candidates, _ = await self.plugin._sts2_resolve_one_query("愤怒", None)
        self.assertEqual(item["_sts2_type"], "cards")
        self.assertEqual(candidates, [])

    async def test_alias_preserves_all_arguments(self):
        event = Event()
        event.message_str = "/尖塔搜索 愤怒 打击"
        captured = []
        async def query(event, arg, type_key):
            captured.append(arg)
            yield "ok"
        self.plugin._sts2_query_common = query
        self.assertEqual([r async for r in self.plugin.sts2_query(event, "愤怒")], ["ok"])
        self.assertEqual(captured, ["愤怒 打击"])

    async def test_background_sync_lifecycle(self):
        client = self.plugin._sts2_client()
        client.sync_sources = AsyncMock(return_value="ok")
        with patch.object(main, "ensure_cjk_font", AsyncMock()):
            await self.plugin.initialize()
            task = self.plugin._sts2_sync_task
            await self.plugin.initialize()
            await asyncio.sleep(0)
            self.assertIs(task, self.plugin._sts2_sync_task)
            client.sync_sources.assert_awaited_once_with(community=True)
            await self.plugin.terminate()
            self.assertTrue(task.cancelled())
            self.plugin.config["sts2_enabled"] = False
            await self.plugin.initialize()
            self.assertIsNone(self.plugin._sts2_sync_task)

    async def test_manual_refresh_preserves_ai_on_outage(self):
        client = self.plugin._sts2_client()
        before = client.ai.data
        client.ai.refresh = AsyncMock(side_effect=TimeoutError())
        client._get_session = AsyncMock()
        client.fetch_all = AsyncMock(return_value={})
        client.get_json = AsyncMock(return_value={"rows": [{"id": "ANGER"}]})
        status = await client.sync_sources(manual=True)
        self.assertIs(client.ai.data, before)
        self.assertIn("AI 同步失败", status)
        self.assertIn("社区统计 3/3", status)
        client.fetch_all.assert_awaited_once_with(force=True)

    async def test_fool_beta_fallback(self):
        client = self.plugin._sts2_client()
        base = {"id": "ANGER", "color": "ironclad"}
        fool = {"id": "EXAMPLE", "color": "fool"}
        client._fetch_entity_list = AsyncMock(side_effect=[[base], [base, fool], [fool]])
        self.assertEqual(await client.fetch_list("cards"), [base, fool])
        self.assertEqual(await client.fetch_list("cards"), [fool])
        self.assertEqual(client._fetch_entity_list.await_count, 3)

    async def test_ai_commands_offline(self):
        self.assertEqual(self.plugin._resolve_sts2_power_scope("奶龙"), ("character", "愚者", "fool"))
        client = self.plugin._sts2_client()
        client.fetch_list = AsyncMock(side_effect=TimeoutError())
        event = Event()
        image_stub = types.SimpleNamespace(fromFileSystem=Path)
        with patch.object(main.Comp, "Image", image_stub, create=True), patch.object(
            main, "STS2_IMAGES_DIR", self.cache.parent
        ):
            for cmd, handler, suffix in (
                ("/AI抓牌 奶龙 1", self.plugin.sts2_ai_table, "1_1"),
                ("/AI从拉到夯 愚者", self.plugin.sts2_ai_reverse, "0_0"),
            ):
                event.message_str = cmd
                result, = [r async for r in handler(event)]
                self.assertEqual(result.name, f"ai_fool_{suffix}.png")
                with Image.open(result) as image:
                    image.verify()

    async def test_ai_catalog_fills_only_missing_images(self):
        client = self.plugin._sts2_client()
        client.fetch_list = AsyncMock(return_value=[{"id": "A", "image_url": "stable"}])
        client._fetch_entity_list = AsyncMock(return_value=[
            {"id": key, "image_url": "beta"} for key in ("A", "B", "C")
        ])
        lookup = await client.ai_catalog("relics", ["A", "B"])
        self.assertEqual(lookup["A"]["image_url"], "stable")
        self.assertEqual(lookup["B"]["image_url"], "beta")
        self.assertNotIn("C", lookup)
        await client.ai_catalog("relics", ["A"])
        client._fetch_entity_list.assert_awaited_once()

    async def test_shared_ai_commands(self):
        client = self.plugin._sts2_client()
        client.fetch_list = AsyncMock(return_value=[])
        client._fetch_entity_list = AsyncMock(return_value=[])
        self.plugin._sts2_icons = AsyncMock(return_value=[])
        event = Event()
        with patch.object(main.Comp, "Image", types.SimpleNamespace(fromFileSystem=Path), create=True), patch.object(
            main, "STS2_IMAGES_DIR", self.cache.parent
        ):
            for arg, key, kind in (
                ("无色", "colorless_0", "cards"),
                ("药水", "potions_0", "potions"),
                ("无色抓牌", "colorless_pick_0", "cards"),
                ("无色 2", "colorless_pick_2", "cards"),
                ("遗物", "shop_0", "relics"),
                ("先古", "ancients_0", "relics"),
                ("捏奥遗物", "neow_0", "relics"),
                ("先古 达弗", "darv_0", "relics"),
            ):
                client.fetch_list.reset_mock()
                event.message_str = "/AI从拉到夯 " + arg
                result, = [r async for r in self.plugin.sts2_ai_reverse(event)]
                client.fetch_list.assert_any_await(kind)
                if kind=="relics" and arg in ("捏奥遗物","先古 达弗"):
                    client.fetch_list.assert_any_await("characters")
                self.assertEqual(result.name, f"ai_{key}_0.png")
                with Image.open(result) as image:
                    image.verify()
            event.message_str = "/AI抓牌 遗物 2"
            result, = [r async for r in self.plugin.sts2_ai_table(event)]
            self.assertIn("只提供全局统计", result)
            event.message_str = "/AI抓牌 无色抓牌 3"
            client.ai.data["cards"] = {}
            result, = [r async for r in self.plugin.sts2_ai_table(event)]
            self.assertIn("第3幕没有出现满 10 次", result)

    def test_colorless_detail(self):
        data = self.plugin._sts2_client().ai.data
        key, card = next(iter(data["colorless"].items()))
        item = {"id": "CARD." + key, "name": card["name"], "_spirenet": data}
        labels = []
        draw_text = images.ImageDraw.ImageDraw.text
        def record(draw, xy, text, *args, **kwargs):
            labels.append(text)
            return draw_text(draw, xy, text, *args, **kwargs)
        with patch.object(images.ImageDraw.ImageDraw, "text", record):
            images.render_sts2_detail(item, "cards")
        self.assertIn("AI 商店购买率 · 全三幕", labels)
        self.assertIn(f"{card['picked'] / card['offered']:.1%}", labels)
        self.assertIn("AI选取率", labels)

    async def test_short_exact_priority(self):
        def items(kind):
            if kind == "characters":
                return [{"id":"IRONCLAD","name":"铁甲战士"}]
            return [{"id":"OTHER","name":"战士"}, {"id":"B","name":"战士之魂"}]
        self.plugin._sts2_client().fetch_list = AsyncMock(side_effect=items)
        async def detail(event, item):
            yield item["_sts2_type"]
        self.plugin._sts2_send_detail = detail
        for scope, expected in [(None,"characters"), ("cards","cards")]:
            self.assertEqual([r async for r in self.plugin._sts2_query_common(
                Event(), "战士", scope)], [expected])
            item, _, _ = await self.plugin._sts2_resolve_one_query("战士", scope)
            self.assertEqual(item["_sts2_type"], expected)
        kinds = ["characters","cards","relics","potions","monsters","events","powers"]
        for i, kind in enumerate(kinds):
            hits = [{"_sts2_type":k,"name":"同名"} for k in reversed(kinds[i:])]
            self.assertEqual(self.plugin._sts2_preferred_exact_result(hits)["_sts2_type"],kind)

    async def test_disabled_shortcut(self):
        self.plugin.config = {"sts2_enabled": False}
        results = [r async for r in self.plugin.sts2_anger(Event())]
        self.assertIn("未启用", results[0])

    async def test_choice_isolation_and_expiration(self):
        self.plugin._sts2_pending_choices["group:test:someone_else"] = {"created_at": time.time(), "items": [{}]}
        results = [r async for r in self.plugin.sts2_select(Event(), "1")]
        self.assertIn("没有可选择", results[0])
        self.plugin._sts2_pending_choices["group:test:user"] = {"created_at": time.time() - 60, "items": [{}]}
        results = [r async for r in self.plugin.sts2_select(Event(), "1")]
        self.assertIn("没有可选择", results[0])

    async def test_cached_statistics_survive_outage(self):
        client = self.plugin._sts2_client()
        client._cache["entity_metrics:cards:solo:a10:IRONCLAD"] = {"fetched_at": 1, "data": {"rows": [{"id": "ANGER", "win_rate": 50}]}}
        client.get_json = AsyncMock(side_effect=TimeoutError())
        data = await client.entity_metric_map("cards", bracket="solo:a10", character="IRONCLAD")
        self.assertEqual(data["ANGER"]["win_rate"], 50)
        client.clear_cache()
        self.assertEqual(json.loads(self.cache.read_text()), {})

    async def test_partial_winrate_response(self):
        client = self.plugin._sts2_client()
        client.entity_metrics = AsyncMock(return_value={"total_runs": 100, "rows": [{"id": "ANGER", "picks": 20, "wins": 5}]})
        client.entity_stats = AsyncMock(side_effect=TimeoutError())
        client.entity_player_breakdown = AsyncMock(return_value=[])
        result = await client.winrate_summary(entity_type="cards", entity_id="ANGER")
        self.assertEqual(result["win_rate"], 25)
        self.assertEqual(result["appearance_rate"], 20)

    def test_community_tiles_and_grid(self):
        rows = [dict(name=str(i), rarity="Rare", win_rate=i//2, picks=1234,
                     icon=b"invalid" if i == 1 else None) for i in range(32)]
        tiles = []
        original = stats_images.draw_rank_tile
        def capture(*args):
            tiles.append((args[3], args[4]["name"]))
            original(*args)
        with patch.object(stats_images, "draw_rank_tile", capture):
            stats_images.render_sts2_card_power_table(
                character_label="无色", title="从拉到夯", rows=rows)
        self.assertEqual([name for y, name in tiles], [str(i) for i in range(32)])
        self.assertTrue(all(tiles[i][0] == tiles[i+1][0] for i in range(0, 32, 2)))
        png = stats_images.render_sts2_card_power_table(
            character_label="涅奥", subtitle="遗物胜率排行", rows=rows[:8][::-1])
        grid = stats_images.render_sts2_power_table_bundle([png]*6, direction="grid")
        with Image.open(io.BytesIO(grid)) as out, Image.open(io.BytesIO(png)) as tile:
            self.assertEqual(out.size, (2*tile.width+10, 3*tile.height+20))

    def test_detail_stats(self):
        data = images.load_snapshot()
        stats = dict(entity_type="relics", win_rate=40, score=5, all_ascension=dict(win_rate=52, score=3))
        for pool, label in (("shop", "购买率"), ("ancients", "选取率")):
            key = next(iter(data[pool]))
            item = dict(id=key, name=key, _sts2_winrate=stats, _spirenet=data)
            self.assertEqual(images.relic_section(item, data)[1][0][0], label)
            for png in (images.render_sts2_detail(item, "relics"),
                        stats_images.render_sts2_winrate(item=item, type_label="遗物", stats=stats)):
                with Image.open(io.BytesIO(png)) as im:
                    im.verify()
        self.assertIsNone(images.relic_section({"id": "UNKNOWN"}, data))
        for kind in ("monsters", "potions", "events", "powers", "characters"):
            with Image.open(io.BytesIO(images.render_sts2_detail({"name": "测试"}, kind))) as im:
                im.verify()

    def test_insight_panels(self):
        ai = images.load_snapshot()
        self.assertEqual(len(ai["insights"]["characters"]), 6)
        for key, role in ai["insights"]["characters"].items():
            self.assertEqual(len(role["axes"]), 6)
            for _, value in role["axes"]:
                self.assertTrue(0 <= value <= 1)
            png = images.render_sts2_detail(dict(id=key, name=key, _spirenet=ai), "characters")
            with Image.open(io.BytesIO(png)) as im:
                self.assertEqual(im.size, (1080, 1050))
                im.verify()
        for kind,key in (("potions","POWER_POTION"),("cards","BLOOD_WALL")):
            png = images.render_sts2_detail(dict(id=key,name=key,_spirenet=ai),kind)
            with Image.open(io.BytesIO(png)) as im:
                im.verify()
        self.assertEqual(images.timing([(9,10),(3,10),(0,10)]),"前期偏好")
        self.assertFalse(images.timing([(9,10),(3,10),(0,2)]))

    def test_help_and_candidate_layout(self):
        from unittest.mock import patch
        from PIL import ImageDraw
        original = ImageDraw.ImageDraw.text
        labels = []

        def record(draw, xy, text, *args, **kwargs):
            labels.append((xy, text))
            return original(draw, xy, text, *args, **kwargs)

        with patch.object(ImageDraw.ImageDraw, "text", record):
            images.render_sts2_overview()
            for cmd in ("/塔 战士", "/选择 1", "/AI抓牌 奶龙 1", "/塔 reset"):
                self.assertIn(cmd, [text for _, text in labels])
            labels.clear()
            png = images.render_sts2_list([{"name": "木札"}], "木扎", 1)
            with Image.open(io.BytesIO(png)) as im:
                y = max(xy[1] for xy, text in labels if "/选择" in text)
                self.assertLess(y + 16, im.height)
                self.assertGreater(y, im.height - 76)

    async def test_winrate_selection_keeps_mode(self):
        client = self.plugin._sts2_client()
        options = [dict(id=k,name=k,_sts2_type="relics",_sts2_type_label="遗物")
                   for k in ("ABACUS","ANCHOR")]
        client.search = AsyncMock(return_value=options)
        client.winrate_summary = AsyncMock(return_value={"win_rate": 36})
        self.plugin._sts2_icon = AsyncMock(return_value=None)
        event = Event()
        with patch.object(main,"save_png",AsyncMock()), patch.object(
                main.Comp,"Image",types.SimpleNamespace(fromFileSystem=str),create=True):
            result = [x async for x in self.plugin._sts2_winrate_common(event,"模糊")]
            self.assertTrue(str(result[0]).endswith("sts2_winrate_candidates.png"))
            event.message_str = "/选择 2"
            result = [x async for x in self.plugin.sts2_select(event,"2")]
            self.assertTrue(str(result[0]).endswith("sts2_winrate.png"))
            self.assertEqual(client.winrate_summary.await_args.kwargs["entity_id"], "ANCHOR")
            self.assertNotIn("group:test:user",self.plugin._sts2_pending_choices)

    def test_event_and_heatmap(self):
        data = images.load_snapshot()
        event = dict(id="ABYSSAL_BATHS",name="深渊浴场",_spirenet=data)
        rows = list(images._event_rows(event,data))
        self.assertGreaterEqual(sum(k=="stage" for k,_ in rows),2)
        self.assertTrue(any(k=="roles" and len(v)==6 for k,v in rows))
        with Image.open(io.BytesIO(images.render_sts2_detail(event,"events"))) as img:
            img.verify()
        row = dict(id="A", name="遗物", picks=100, win_rate=50)
        png = stats_images.render_relic_comparison("涅奥", [("a","战士"),("b","猎手")],
            [dict(character="a",rows=[row]),dict(character="b",rows=[row])],{},True,100,12)
        with Image.open(io.BytesIO(png)) as img:
            self.assertEqual(img.height, 226+82)
            img.verify()

    async def test_both_ancient_views(self):
        client = self.plugin._sts2_client()
        client.fetch_list = AsyncMock(return_value=[dict(id="FISHING_ROD",name="钓鱼竿",rarity_key="Ancient")])
        client.ai_catalog = AsyncMock(return_value={})
        client.entity_metric_map = AsyncMock(return_value={"FISHING_ROD":dict(win_rate=25,picks=200,wins=50)})
        self.plugin._sts2_icons = AsyncMock(return_value=[None])
        self.plugin._comparison_portraits = AsyncMock(return_value=[None]*6)
        e = Event()
        with patch.object(main.Comp,"Image",types.SimpleNamespace(fromFileSystem=Path),create=True), patch.object(
            main,"STS2_IMAGES_DIR",self.cache.parent
        ):
            e.chain_result = lambda parts: parts
            for ai in (True,False):
                for mode in ("","对比","分档"):
                    e.message_str = ("/AI抓牌" if ai else "/从夯到拉")+" 涅奥"+(" "+mode if mode else "")
                    gen = self.plugin.sts2_ai_table(e) if ai else self.plugin._sts2_power_table_common(
                        e,"",command="从夯到拉",reverse=True)
                    result, = [r async for r in gen]
                    expected = [1570,1176] if ai else [1176,1570]
                    if mode:
                        expected = [1176 if mode=="对比" else 1570]
                    self.assertEqual(len(result),len(expected))
                    for path,width in zip(result,expected):
                        with Image.open(path) as im:
                            self.assertEqual(im.width,width)
                            im.verify()

    def test_stage_totals(self):
        data=images.load_snapshot()
        belt = list(images._event_rows({"id":"ENDLESS_CONVEYOR"},data))
        self.assertEqual(sum(k=="stage" for k,v in belt),3)
        stages=data["events"]["ABYSSAL_BATHS"]
        rows=[dict(option=k,chosen=n) for k,n in zip(
            ["IMMERSE","ABSTAIN","LINGER","EXIT_BATHS"],[3,7,16,3])]
        pairs,other=images._event_breakdown("ABYSSAL_BATHS",stages,rows)
        self.assertEqual(pairs["ABSTAIN"],(7,10))
        self.assertEqual(pairs["LINGER"],(16,19))
        self.assertFalse(other)
        for r in data["ancients"].values():
            self.assertEqual(list(map(sum,zip(*r["by_role"].values()))),[r["picked"],r["offered"]])

    def test_renderers(self):
        item = {"id": "ANGER", "name": "愤怒", "description": "造成 6 点伤害。", "cost": 0, "type": "攻击"}
        outputs = [images.render_sts2_overview(), images.render_sts2_detail(item, "cards"), stats_images.render_sts2_winrate(item=item, type_label="卡牌", stats={"ascension": 10, "sample_runs": 100, "wins": 50, "win_rate": 50}), stats_images.render_sts2_card_power_table(title="从夯到拉", character_label="战士", rows=[{"name": "愤怒", "win_rate": 50, "picks": 100}], ascension_label="A10")]
        for png in outputs:
            with Image.open(io.BytesIO(png)) as image:
                image.verify()
        preview = ROOT / "test-output"
        preview.mkdir(exist_ok=True)
        (preview / "overview.png").write_bytes(outputs[0])
        (preview / "detail.png").write_bytes(outputs[1])


if __name__ == "__main__":
    unittest.main()
