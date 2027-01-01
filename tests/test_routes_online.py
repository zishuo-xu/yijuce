"""Online navigation is advisor-only even on updated or misleading pages."""

import json
import unittest
from unittest.mock import Mock, patch

from test_discovery import Lab, fresh, home, pick

import navigator
import routegraph
import surface


class Shortest(unittest.TestCase):
    def test_cycles_ambiguity_and_depth(self):
        graph = routegraph.Graph()
        graph.record("home", "a", "A", ["intro"])
        graph.record("A", "loop", "home", ["x"])
        graph.record("A", "b", "B", ["x", "y"])
        self.assertIsNone(graph.first("home", ["a"], ["x", "y"], depth=1))
        self.assertEqual(graph.first("home", ["a"], ["x", "y"]), "a")
        self.assertIsNone(graph.first("home", ["unknown"], ["x"]))
        self.assertIsNone(graph.first("home", ["a"], ["intro", "x"]))
        graph.record("home", "d", "D", [])
        graph.record("D", "b", "B", ["x", "y"])
        self.assertIsNone(graph.first("home", ["a", "d"], ["x", "y"]))
        graph.record("home", "c", "C", ["x", "y"])
        self.assertEqual(graph.first("home", ["a", "d", "c"], ["x", "y"]), "c")
        self.assertIsNone(graph.first("home", ["c"], []))

    def test_expiry_and_capacity_are_not_soft_limits(self):
        tick = Mock(return_value=4.0)
        g = routegraph.Graph(clock=tick, limit=2, ttl=2)
        for a in "xyz":
            g.record("s", a, "end" + a, [a])
        self.assertIsNone(g.first("s", "xyz", "x"))
        self.assertEqual(g.first("s", "xyz", "z"), "z")
        tick.return_value = 6
        self.assertIsNone(g.first("s", "xyz", "z"))
        g.record("a", "b", "c", ["ans"])
        tick.return_value = 1
        self.assertIsNone(g.first("a", "b", ["ans"]))

    def test_latest_features_are_never_pooled(self):
        g = routegraph.Graph()
        g.record("p", "a", "q", ["x"])
        g.record("p", "a", "q", ["y"])
        self.assertIsNone(g.first("p", ["a"], ["x", "y"]))
        self.assertFalse(g.contradicts("p", "a", "q", [], ["x"]))
        self.assertTrue(g.contradicts("p", "a", "q", [], ["y"]))
        self.assertIsNone(g.first("p", ["a"], ["y"]))

    def test_device_and_epoch_boundaries(self):
        book = navigator.Memory()
        book.scope("opaque-device-1")
        book.remember("p", "g", "k")
        book.scope("opaque-device-1")
        epoch = book.epoch
        self.assertEqual(book.get("p", "g"), "k")
        self.assertNotIn("opaque-device", str(book.__dict__))
        book.scope("opaque-device-2")
        self.assertIsNone(book.get("p", "g"))
        book.remember("p", "g", "k", epoch=epoch)
        self.assertIsNone(book.get("p", "g"))
        book.remember("p", "g", "k")
        with patch("navigator.time.monotonic", return_value=0):
            self.assertIsNone(book.get("p", "g"))


class Live(unittest.TestCase):
    def setUp(self):
        self.d = Lab(
            {
                "home": home(["城市目录", "书籍指南"]),
                "a": fresh(["朝向", "长度", "深度"]),
                "b": fresh(["风向"]),
            },
            {("home", "城市目录"): "a", ("home", "书籍指南"): "b"},
        )
        self.book = navigator.Memory()

    def explore(self, goal, chooser=None, watch=()):
        nav = navigator.Navigator(
            self.d, choose=chooser or Mock(side_effect=AssertionError), book=self.book, interest=watch
        )
        _, v, r = nav.seek(self.d.page(), ["seek", goal])
        return v, r

    def test_future_feature_can_suggest_a_new_goal_without_disclosing_it(self):
        decide = Mock(side_effect=pick("城市目录"))
        v, r = self.explore("朝向", decide, ["长度"])
        self.assertEqual(v["status"], "pass")
        self.assertNotIn("长度", json.dumps(r, ensure_ascii=False))
        self.assertNotIn("长度", str(decide.call_args))
        self.assertNotIn("长度", str(self.book.graph.edges))
        v, r = self.explore("长度")
        self.assertEqual(v["status"], "pass")
        self.assertEqual(r["trace"][0]["via"], "页面关系")
        self.assertEqual(r["decisions"], 0)
        self.assertEqual(len(r["samples"]), 2)
        self.assertEqual(self.d.actions, ["城市目录", "返回"] * 2)
        self.assertIsNone(self.book.predict(r["origin"], ["深度"], surface.project(home(), ()).choices))

    def test_missing_target_retracts_old_hint_and_replans_on_current_candidates(self):
        self.explore("朝向", pick("城市目录"), ["长度"])
        self.d.pages["a"] = fresh(["朝向"])
        self.d.pages["b"] = fresh(["风向", "长度"])
        self.d.actions = []
        v, r = self.explore("长度")
        self.assertEqual(v["status"], "pass", r)
        self.assertEqual(r["withdrawals"], 1)
        self.assertEqual(self.d.actions, ["城市目录", "返回", "书籍指南", "返回"])
        self.d.actions = []
        self.assertEqual(self.explore("长度")[0]["status"], "pass")
        self.assertEqual(self.d.actions, ["书籍指南", "返回"])
        self.book.clear()
        self.assertFalse(self.book.graph.edges)
        self.assertFalse(self.book.entries)

    def test_unfinished_or_failed_attempt_cannot_teach_an_edge(self):
        v, r = self.explore(
            "未出现", lambda q: {"order": [row["name"] for row in q["candidates"]]}, ["长度"]
        )
        self.assertEqual(v["status"], "review")
        self.assertTrue(r["restored"])
        self.assertFalse(self.book.graph.edges)

    def test_interest_is_limited_and_excludes_conversation(self):
        plans = [
            dict(
                steps=[
                    ["open", "小艺"],
                    ["seek", str(i)],
                    ["type", "绝不能记录"],
                    ["verify", "semantic", "核对回答"],
                ]
            )
            for i in range(55)
        ]
        labels = navigator.interest(plans)
        self.assertEqual(labels, tuple(str(i) for i in range(32)))
