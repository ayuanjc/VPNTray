# -*- coding: utf-8 -*-
"""AI 档案（锁 IP / 同 IP 热切 / 漂移）与 configgen 的一档一组集成。

产品最不能出的错是「同一账号被悄悄换到另一个出口」。这组用例把那条线钉死：
锁住之后，除了显式解锁，任何路径都不能让绑定节点跑到别的 IP 上。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vpntray import aiaccounts, ai_exitmap, configgen  # noqa: E402

EXITMAP = {
    "version": 1, "built_at": 10 ** 12, "group": "🚀节点选择",
    "exits": {"1.1.1.1": {"ip": "1.1.1.1", "loc": "JP", "nodes": ["jp-1", "jp-2"]},
              "2.2.2.2": {"ip": "2.2.2.2", "loc": "US", "nodes": ["us-1"]}},
    "node_map": {"jp-1": "1.1.1.1", "jp-2": "1.1.1.1", "us-1": "2.2.2.2"},
}


class _S(dict):
    def save(self) -> None:
        self["_saved"] = True


def _sub():
    return {
        "proxies": [{"name": n, "type": "ss", "server": "1.1.1.1", "port": 443,
                     "cipher": "aes-128-gcm", "password": "x"}
                    for n in ("jp-1", "jp-2", "us-1")],
        "proxy-groups": [{"name": "节点选择", "type": "select",
                          "proxies": ["jp-1", "jp-2", "us-1"]}],
        "rules": ["MATCH,节点选择"],
    }


def _settings(**kw):
    s = _S(mixed_port=7891, ai_enabled=False, ai_port_base=17891,
           ai_block_regions=[], ai_prefer_regions=[])
    s.update(kw)
    return s


class Accounts(unittest.TestCase):
    def setUp(self):
        self._old = aiaccounts.ACCOUNTS
        self._dir = tempfile.TemporaryDirectory()
        aiaccounts.ACCOUNTS = Path(self._dir.name) / "acc.json"
        self.db = aiaccounts.load()

    def tearDown(self):
        aiaccounts.ACCOUNTS = self._old
        self._dir.cleanup()

    def _mk(self, pid="claude", service="anthropic", **kw):
        ok, why, p = aiaccounts.upsert(self.db, {"id": pid, "service": service, **kw})
        self.assertTrue(ok, why)
        return p

    def test_validate_rules(self):
        self.assertFalse(aiaccounts.validate(aiaccounts.blank("Bad Id", "openai"))[0])
        bad = aiaccounts.blank("ok", "openai")
        bad["service"] = "nope"          # blank 会把未知 service 归成 custom，这里绕过它
        self.assertFalse(aiaccounts.validate(bad)[0])
        p = aiaccounts.blank("ok", "openai")
        p["purity_floor"] = 120
        self.assertFalse(aiaccounts.validate(p)[0])
        self.assertTrue(aiaccounts.validate(aiaccounts.blank("claude-code", "anthropic"))[0])

    def test_bind_group(self):
        self.assertEqual(aiaccounts.bind_group("claude-code"), "AI-claude-code")

    def test_upsert_ignores_locked_ip(self):
        # 一次编辑不能顺手把锚点换掉 —— 锁只能走 lock()/unlock()
        p = self._mk(locked_ip="9.9.9.9")
        self.assertEqual(p["locked_ip"], "")

    def test_upsert_persists(self):
        self._mk()
        again = aiaccounts.load()
        self.assertEqual(len(again["profiles"]), 1)
        self.assertEqual(again["profiles"][0]["bind_group"], "AI-claude")

    def test_remove(self):
        self._mk()
        ok, _ = aiaccounts.remove(self.db, "claude")
        self.assertTrue(ok)
        self.assertFalse(aiaccounts.remove(self.db, "claude")[0])

    def test_lock_conflict(self):
        p = self._mk()
        self.assertTrue(aiaccounts.lock(p, "1.1.1.1")[0])
        ok, why = aiaccounts.lock(p, "2.2.2.2")
        self.assertFalse(ok)
        self.assertIn("先解锁", why)

    def test_lock_needs_ip(self):
        p = self._mk()
        self.assertFalse(aiaccounts.lock(p, "")[0])

    def test_unlock_records_reason(self):
        p = self._mk()
        aiaccounts.lock(p, "1.1.1.1")
        self.assertFalse(aiaccounts.unlock(p) == (False, "这个档案还没锁定"))
        self.assertEqual(p["locked_ip"], "")
        self.assertTrue(any("解锁" in str(e.get("why")) for e in p["drift_log"]))

    def test_assign_node_matrix(self):
        p = self._mk()
        self.assertEqual(aiaccounts.assign_node(p, "us-1", EXITMAP), (True, ""))
        aiaccounts.lock(p, "1.1.1.1")
        self.assertTrue(aiaccounts.assign_node(p, "jp-2", EXITMAP)[0])
        ok, why = aiaccounts.assign_node(p, "us-1", EXITMAP)
        self.assertFalse(ok)
        self.assertIn("2.2.2.2", why)
        # 画像里没有的节点：放行但提示（未知 ≠ 不匹配）
        ok, why = aiaccounts.assign_node(p, "zz", EXITMAP)
        self.assertTrue(ok)
        self.assertIn("重建画像", why)

    def test_refresh_pool(self):
        p = self._mk()
        self.assertEqual(aiaccounts.refresh_pool(p, EXITMAP), [])
        aiaccounts.lock(p, "1.1.1.1")
        self.assertEqual(aiaccounts.refresh_pool(p, EXITMAP), ["jp-1", "jp-2"])

    def test_heal_same_ip(self):
        p = self._mk()
        self.assertEqual(aiaccounts.heal_same_ip(p, EXITMAP, lambda n: True, lambda n: None),
                         {"healed": False, "reason": "unlocked"})
        aiaccounts.lock(p, "1.1.1.1")
        p["bind_node"] = "jp-1"
        picked = []
        got = aiaccounts.heal_same_ip(p, EXITMAP, lambda n: True, picked.append)
        self.assertTrue(got["healed"])
        self.assertEqual(got["node"], "jp-2")
        self.assertEqual(picked, ["jp-2"])
        self.assertEqual(p["bind_node"], "jp-2")

    def test_heal_no_sibling(self):
        p = self._mk()
        aiaccounts.lock(p, "1.1.1.1")
        p["bind_node"] = "jp-2"
        got = aiaccounts.heal_same_ip(p, EXITMAP, lambda n: True, lambda n: None)
        # 池里只剩 jp-1，能热切
        self.assertTrue(got["healed"])
        p["bind_node"] = "jp-1"
        p["ip_pool"] = []
        got = aiaccounts.heal_same_ip(p, {"exits": {"1.1.1.1": {"nodes": ["jp-1"]}},
                                          "node_map": {"jp-1": "1.1.1.1"}},
                                      lambda n: True, lambda n: None)
        self.assertEqual(got["reason"], "no-sibling")

    def test_heal_pool_dead(self):
        p = self._mk()
        aiaccounts.lock(p, "1.1.1.1")
        p["bind_node"] = "jp-1"
        got = aiaccounts.heal_same_ip(p, EXITMAP, lambda n: False, lambda n: None)
        self.assertEqual(got, {"healed": False, "reason": "pool-dead"})

    def test_note_exit_drift(self):
        p = self._mk()
        self.assertIsNone(aiaccounts.note_exit(p, "1.1.1.1"))
        aiaccounts.lock(p, "1.1.1.1")
        self.assertIsNone(aiaccounts.note_exit(p, "1.1.1.1"))
        ent = aiaccounts.note_exit(p, "3.3.3.3")
        self.assertEqual(ent["to"], "3.3.3.3")
        self.assertEqual(ent["locked"], "1.1.1.1")
        self.assertEqual(aiaccounts.drift_count(p), 1)

    def test_drift_count_excludes_unlock(self):
        p = self._mk()
        aiaccounts.lock(p, "1.1.1.1")
        p["drift_log"].append({"ts": 2 ** 31, "from": "1.1.1.1", "to": "",
                               "why": "解锁 用户操作"})
        self.assertEqual(aiaccounts.drift_count(p), 0)

    def test_summary_shape(self):
        p = self._mk()
        aiaccounts.lock(p, "1.1.1.1")
        aiaccounts.refresh_pool(p, EXITMAP)
        p["last_probe"] = {"anthropic": {"state": "ok"}}
        s = aiaccounts.summary(p)
        self.assertTrue(s["locked"])
        self.assertEqual(s["pool_size"], 2)
        self.assertEqual(s["probe_worst"], "ok")
        self.assertTrue(s["probe_ready"])
        self.assertEqual(s["service_label"], "Anthropic / Claude")


class ProfileGroups(unittest.TestCase):
    def _prof(self, pid="claude", ip="1.1.1.1", service="anthropic", **kw):
        p = aiaccounts.blank(pid, service)
        p["locked_ip"] = ip
        p.update(kw)
        return p

    def test_group_listener_rule(self):
        cfg = configgen.build(_sub(), _settings(),
                              profiles=[self._prof()], exitmap=EXITMAP)
        groups = {g["name"]: g for g in cfg["proxy-groups"]}
        self.assertIn("AI-claude", groups)
        self.assertEqual(groups["AI-claude"]["proxies"], ["jp-1", "jp-2"])
        li = {l["name"]: l for l in cfg["listeners"]}
        self.assertEqual(li["ai-claude"]["port"], 17891)
        self.assertEqual(li["ai-claude"]["proxy"], "AI-claude")
        self.assertIn("DOMAIN-SUFFIX,claude.ai,AI-claude", cfg["rules"])
        # 域名规则必须在最前面，压过 MATCH
        self.assertEqual(cfg["rules"][0], "DOMAIN-SUFFIX,anthropic.com,AI-claude")

    def test_empty_pool_builds_nothing(self):
        # 机场换了落地机：锁的 IP 在画像里已经不存在 → 宁可不建组
        cfg = configgen.build(_sub(), _settings(),
                              profiles=[self._prof(ip="9.9.9.9")], exitmap=EXITMAP)
        self.assertNotIn("AI-claude", [g["name"] for g in cfg["proxy-groups"]])
        self.assertFalse([l for l in cfg.get("listeners") or []
                          if str(l.get("name")).startswith("ai-")])
        self.assertFalse([r for r in cfg["rules"] if r.endswith(",AI-claude")])

    def test_unlocked_profile_ignored(self):
        p = aiaccounts.blank("free", "openai")
        cfg = configgen.build(_sub(), _settings(), profiles=[p], exitmap=EXITMAP)
        self.assertNotIn("AI-free", [g["name"] for g in cfg["proxy-groups"]])

    def test_two_profiles_same_service_no_domain_rule(self):
        a = self._prof("a1", "1.1.1.1", "anthropic")
        b = self._prof("b1", "2.2.2.2", "anthropic")
        cfg = configgen.build(_sub(), _settings(), profiles=[a, b], exitmap=EXITMAP)
        names = [g["name"] for g in cfg["proxy-groups"]]
        self.assertIn("AI-a1", names)
        self.assertIn("AI-b1", names)
        # 两个同服务档案：域名规则无法表达，只能靠端口区分
        self.assertFalse([r for r in cfg["rules"] if r.endswith(",AI-a1")
                          or r.endswith(",AI-b1")])
        ports = {l["proxy"]: l["port"] for l in cfg["listeners"]}
        self.assertEqual(sorted(ports.values()), [17891, 17892])

    def test_disabled_profile_ignored(self):
        cfg = configgen.build(_sub(), _settings(),
                              profiles=[self._prof(enabled=False)], exitmap=EXITMAP)
        self.assertNotIn("AI-claude", [g["name"] for g in cfg["proxy-groups"]])

    def test_user_listener_preserved(self):
        old = configgen.CONFIG
        with tempfile.TemporaryDirectory() as d:
            configgen.CONFIG = Path(d) / "config.yaml"
            try:
                (Path(d) / "config.yaml").write_text(
                    "listeners:\n  - name: mine\n    type: socks\n    port: 1080\n    proxy: 节点选择\n",
                    encoding="utf-8")
                cfg = configgen.build(_sub(), _settings(),
                                      profiles=[self._prof()], exitmap=EXITMAP)
                names = [l["name"] for l in cfg["listeners"]]
                self.assertIn("mine", names)
                self.assertIn("ai-claude", names)
            finally:
                configgen.CONFIG = old


if __name__ == "__main__":
    unittest.main()
