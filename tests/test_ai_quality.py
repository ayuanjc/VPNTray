# -*- coding: utf-8 -*-
"""出口质量硬门槛（ai_purity_floor）与 IPv6 出口排除。"""
from __future__ import annotations

import unittest
from unittest import mock

from vpntray import ai_exitmap, aiaccounts, configgen

IP = "67.159.48.146"


def _exitmap(pairs):
    """pairs: [(node, ip)] → 画像。"""
    exits = {}
    node_map = {}
    for node, ip in pairs:
        exits.setdefault(ip, {"ip": ip, "loc": "SG", "colo": "SIN", "nodes": []})
        exits[ip]["nodes"].append(node)
        node_map[node] = ip
    return {"version": 1, "exits": exits, "node_map": node_map}


SETTINGS = {"ai_purity_floor": 60}


class V6(unittest.TestCase):
    def test_is_v6(self):
        self.assertTrue(ai_exitmap.is_v6("2605:8340:0:4d::2"))
        self.assertFalse(ai_exitmap.is_v6("67.159.48.146"))
        self.assertFalse(ai_exitmap.is_v6(""))

    def test_v6_nodes_lists_names(self):
        m = _exitmap([("a", IP), ("b", "2605:8340:0:4d::2"), ("c", "2605:8340:0:4d::2")])
        self.assertEqual(sorted(ai_exitmap.v6_nodes(m)), ["b", "c"])
        self.assertEqual(ai_exitmap.v6_nodes(None), [])

    def test_assign_hints_when_unlocked_and_v6(self):
        m = _exitmap([("v6node", "2605:8340:0:4d::2")])
        ok, why = aiaccounts.assign_node({"locked_ip": ""}, "v6node", m)
        self.assertTrue(ok)                     # 未锁仍然放行
        self.assertIn("IPv6", why)

    def test_assign_silent_for_v4(self):
        m = _exitmap([("n", IP)])
        self.assertEqual(aiaccounts.assign_node({"locked_ip": ""}, "n", m), (True, ""))


class PurityFilter(unittest.TestCase):
    def test_drops_below_floor(self):
        pool = ["good", "bad", "unknown"]
        scores = {"good": {"score": 88}, "bad": {"score": 30}}
        with mock.patch("vpntray.purity.load_all", return_value=scores):
            self.assertEqual(configgen._ai_purity_filter(pool, SETTINGS), ["good", "unknown"])

    def test_floor_zero_disables(self):
        with mock.patch("vpntray.purity.load_all", return_value={"bad": {"score": 5}}):
            self.assertEqual(configgen._ai_purity_filter(["bad"], {"ai_purity_floor": 0}), ["bad"])

    def test_all_below_floor_falls_back(self):
        """全被剔光必须整体回退：组消失＝listener 消失＝档案功能失效。"""
        with mock.patch("vpntray.purity.load_all", return_value={"a": {"score": 10}, "b": {"score": 20}}):
            self.assertEqual(configgen._ai_purity_filter(["a", "b"], SETTINGS), ["a", "b"])

    def test_broken_cache_does_not_filter(self):
        with mock.patch("vpntray.purity.load_all", side_effect=RuntimeError("boom")):
            self.assertEqual(configgen._ai_purity_filter(["a"], SETTINGS), ["a"])

    def test_garbage_scores_ignored(self):
        with mock.patch("vpntray.purity.load_all", return_value={"a": {"score": "x"}, "b": None}):
            self.assertEqual(configgen._ai_purity_filter(["a", "b"], SETTINGS), ["a", "b"])


class GroupWithFloor(unittest.TestCase):
    def _build(self, scores):
        m = _exitmap([("n1", IP), ("n2", IP), ("n3", IP)])
        prof = [{"id": "claude-main", "locked_ip": IP, "enabled": True, "bind_node": "n2"}]
        with mock.patch("vpntray.purity.load_all", return_value=scores):
            groups, _ = configgen._ai_profile_groups(
                ["n1", "n2", "n3"], SETTINGS, prof, m)
        return groups

    def test_floor_applied_and_pin_first(self):
        g = self._build({"n1": {"score": 95}, "n2": {"score": 92}, "n3": {"score": 10}})[0]
        self.assertEqual(g["name"], "AI-claude-main")
        self.assertEqual(g["proxies"], ["n2", "n1"])       # pin 在前，低分 n3 被剔

    def test_no_records_keeps_all(self):
        g = self._build({})[0]
        self.assertEqual(sorted(g["proxies"]), ["n1", "n2", "n3"])


if __name__ == "__main__":
    unittest.main()
