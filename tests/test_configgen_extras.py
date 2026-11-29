# -*- coding: utf-8 -*-
"""configgen 用户手写段保留 + 悬空引用修正。

现场故障：用户手改了 data/config.yaml 的 listeners（us-chrome:7893 /
codex-sg:7900 / gemini-us:7901，各绑一个固定节点给 Claude / Codex / Gemini），
换订阅后那些节点名消失，磁盘上的配置就变成 mihomo 起不来的样子：

    level=fatal msg="Parse config error: rules[0]
        [DOMAIN-SUFFIX,claude.ai,🇺🇸|美国-家宽 01 5倍消耗]
        error: proxy [🇺🇸|美国-家宽 01 5倍消耗] not found"

而 reload 不校验，所以用户点「更新订阅」一切正常，下次开机整机断网。
这组用例锁死两条：手写段不能被抹掉；抹不掉就必须修好引用。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vpntray import configgen  # noqa: E402


class _S(dict):
    def save(self) -> None:
        self["_saved"] = True


def _sub():
    return {
        "proxies": [{"name": "HK-1", "type": "ss", "server": "1.1.1.1", "port": 443,
                     "cipher": "aes-128-gcm", "password": "x"},
                    {"name": "JP-1", "type": "ss", "server": "1.1.1.2", "port": 443,
                     "cipher": "aes-128-gcm", "password": "x"}],
        "proxy-groups": [{"name": "节点选择", "type": "select",
                          "proxies": ["HK-1", "JP-1"]}],
        "rules": ["MATCH,节点选择"],
    }


def _settings(**kw):
    s = _S(mixed_port=7891, ai_enabled=False, scene_auto=False,
           ai_block_regions=["香港"], ai_prefer_regions=["日本", "新加坡"])
    s.update(kw)
    return s


class RulePolicy(unittest.TestCase):
    def test_plain_suffix(self):
        self.assertEqual(configgen._rule_policy("DOMAIN-SUFFIX,claude.ai,节点选择"), "节点选择")

    def test_mixed_node_name_with_pipe(self):
        rule = "DOMAIN-SUFFIX,claude.ai,🇺🇸|美国-家宽 01 5倍消耗"
        self.assertEqual(configgen._rule_policy(rule), "🇺🇸|美国-家宽 01 5倍消耗")

    def test_no_resolve_is_modifier(self):
        self.assertEqual(configgen._rule_policy("GEOIP,cn,DIRECT,no-resolve"), "DIRECT")

    def test_match(self):
        self.assertEqual(configgen._rule_policy("MATCH,节点选择"), "节点选择")

    def test_rule_set(self):
        self.assertEqual(configgen._rule_policy("RULE-SET,Apple,DIRECT"), "DIRECT")

    def test_reject(self):
        self.assertEqual(configgen._rule_policy("DOMAIN-KEYWORD,ads,REJECT"), "REJECT")


class Rewire(unittest.TestCase):
    def test_only_policy_replaced(self):
        rule = "DOMAIN-SUFFIX,claude.ai,旧节点"
        self.assertEqual(configgen._rewire(rule, "旧节点", "节点选择"),
                         "DOMAIN-SUFFIX,claude.ai,节点选择")

    def test_domain_segment_untouched_when_same_word(self):
        # 域名和策略同名时只能替换最后那次
        rule = "DOMAIN-SUFFIX,foo.direct,foo.direct"
        self.assertEqual(configgen._rewire(rule, "foo.direct", "节点选择"),
                         "DOMAIN-SUFFIX,foo.direct,节点选择")


class Sanitize(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = configgen.CONFIG
        configgen.CONFIG = Path(self.tmp.name) / "config.yaml"

    def tearDown(self):
        configgen.CONFIG = self._old
        self.tmp.cleanup()

    def _write_existing(self, body: str) -> None:
        configgen.CONFIG.write_text(body, encoding="utf-8")

    def _build(self):
        return configgen.build(_sub(), _settings())

    def test_no_existing_file_means_no_listeners(self):
        cfg = self._build()
        self.assertNotIn("listeners", cfg)

    def test_user_listeners_survive_rebuild(self):
        self._write_existing(
            "listeners:\n"
            "  - name: codex-sg\n"
            "    type: mixed\n"
            "    port: 7900\n"
            "    proxy: JP-1\n"
        )
        cfg = self._build()
        self.assertEqual(len(cfg["listeners"]), 1)
        self.assertEqual(cfg["listeners"][0]["name"], "codex-sg")
        # 节点还在，不许改
        self.assertEqual(cfg["listeners"][0]["proxy"], "JP-1")

    def test_dangling_listener_rewired_to_main_group(self):
        self._write_existing(
            "listeners:\n"
            "  - name: us-chrome\n"
            "    type: mixed\n"
            "    port: 7893\n"
            "    proxy: 🇺🇸|美国-家宽 01 5倍消耗\n"
        )
        with self.assertLogs("config", level="INFO") as cm:
            cfg = self._build()
        self.assertEqual(cfg["listeners"][0]["proxy"], "节点选择")
        self.assertTrue(any("listener" in m for m in cm.output))

    def test_listener_may_target_group(self):
        self._write_existing(
            "listeners:\n"
            "  - name: g\n"
            "    port: 7901\n"
            "    proxy: 节点选择\n"
        )
        cfg = self._build()
        self.assertEqual(cfg["listeners"][0]["proxy"], "节点选择")

    def test_dangling_rule_rewired(self):
        cfg = self._build()
        cfg["rules"].insert(0, "DOMAIN-SUFFIX,claude.ai,🇺🇸|美国-家宽 01 5倍消耗")
        fixed = configgen._sanitize(cfg, "节点选择")
        self.assertIn("DOMAIN-SUFFIX,claude.ai,节点选择", fixed["rules"])

    def test_rewired_config_references_only_known_names(self):
        self._write_existing(
            "listeners:\n"
            "  - name: a\n"
            "    port: 7893\n"
            "    proxy: 已消失的节点\n"
            "  - name: b\n"
            "    port: 7900\n"
            "    proxy: JP-1\n"
        )
        cfg = self._build()
        known = configgen._known_policies(cfg)
        for item in cfg["listeners"]:
            self.assertIn(item["proxy"], known)
        for rule in cfg["rules"]:
            policy = configgen._rule_policy(rule)
            if policy:
                self.assertIn(policy, known, f"规则悬空: {rule}")


if __name__ == "__main__":
    unittest.main()
