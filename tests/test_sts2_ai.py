"""Exercise the shipped six-role snapshot without network access."""
import json
import unittest

from sts2 import sts2_spirenet as ai


class RankingTests(unittest.TestCase):
    def test_all_rankings(self):
        data = json.loads(ai.SEED.read_text(encoding="utf-8"))
        for role in ai.ROLES:
            for act in range(4):
                rows, starters = ai.ranking(data, role, act, True)
                self.assertTrue(rows)
                self.assertTrue(0 < len(starters) <= 10)
                self.assertTrue(all(r["rarity"] == "Basic" for r in starters))
                self.assertTrue(all(r["rarity"] in {"Common", "Uncommon", "Rare"} for r in rows))
                self.assertFalse({r["id"] for r in rows} & set(data["starters"]))
                self.assertTrue(all(r["offered"] > 0 for r in rows))
                rev, same = ai.ranking(data, role, act, False)
                self.assertEqual({r["id"]: r["rarity"] for r in rows},
                                 {r["id"]: r["rarity"] for r in rev})
                self.assertEqual(starters, same)
                rates = [r["rate"] for r in rows]
                self.assertEqual(sorted(rates, reverse=True), rates)
                self.assertEqual(sorted(rates), [r["rate"] for r in rev])

    def test_weighted_and_no_sample(self):
        fixture = {"roles": {"test": {"X": dict(name="X", counts=[[0, 1], [9, 9], [0, 0]])}},
                   "starters": {}}
        rates = lambda act: [r["rate"] for r in ai.ranking(fixture, "test", act, True)[0]]
        self.assertEqual(rates(0), [0.9])
        self.assertEqual(rates(1), [0])
        self.assertEqual(rates(3), [])

    def test_colorless_shop_and_reward_threshold(self):
        fixture = {
            "colorless": {
                "X": dict(name="X", picked=3, offered=30),
                "Y": dict(name="Y", picked=2, offered=4),
                "Z": dict(name="Z", picked=0, offered=0),
            },
            "cards": {"X": [[9, 9], [0, 10], [0, 0]], "Z": [[1, 1], [0, 0], [0, 0]]},
            "starters": {},
        }
        shop, _ = ai.ranking(fixture, "colorless", 0, True)
        self.assertEqual([(r["id"], r["rate"]) for r in shop], [("Y", 0.5), ("X", 0.1)])
        for act, expected in enumerate(([9 / 19], [], [0.0], [])):
            rows, _ = ai.ranking(fixture, "colorless_pick", act, True)
            self.assertEqual([r["rate"] for r in rows], expected)

    def test_shared_pools(self):
        data = json.loads(ai.SEED.read_text(encoding="utf-8"))
        for key in ("colorless", "shop", "ancients"):
            rows, starters = ai.ranking(data, key, 0, True)
            self.assertFalse(starters)
            self.assertEqual(len(rows), len(data[key]))
            self.assertTrue(all(0 <= r["picked"] <= r["offered"] and r["offered"] for r in rows))
            rev, _ = ai.ranking(data, key, 0, False)
            self.assertEqual([r["rate"] for r in rows], [r["rate"] for r in reversed(rev)])
        neow, _ = ai.ranking(data, "ancients", 0, True, "neow")
        self.assertTrue(neow)
        self.assertTrue(all(r["source"] == "neow" for r in neow))
