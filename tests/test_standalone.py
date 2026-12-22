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
                ("无色抓牌", "colorless_pick_0", "cards"),
                ("无色 2", "colorless_pick_2", "cards"),
                ("遗物", "shop_0", "relics"),
                ("先古", "ancients_0", "relics"),
                ("捏奥遗物", "neow_0", "relics"),
                ("先古 达弗", "darv_0", "relics"),
            ):
                event.message_str = "/AI从拉到夯 " + arg
                result, = [r async for r in self.plugin.sts2_ai_reverse(event)]
                client.fetch_list.assert_awaited_with(kind)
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
