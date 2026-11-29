"""订阅体检：机场的「软拒绝」不能被当成正常订阅。

现场故障（2026-11-28）：账号在机场侧设备数超限后，订阅接口仍然返回
HTTP 200 / 470 KB，但 proxies 里只剩一条名叫「使用的设备过多」的占位节点，
服务端把所有真节点变成 trojan authentication failed（status code 200）。
旧代码认不出占位节点，于是：缓存被污染、配置被 0 节点覆盖，
用户看到的现象是「所有节点突然全挂」，日志里只有 authentication failed。
"""

import unittest

import yaml

from vpntray import subscription


def _raw(proxies, groups=("主组",), extra=None):
    cfg = {
        "proxies": proxies,
        "proxy-groups": [
            {"name": g, "type": "select", "proxies": ["DIRECT"]} for g in groups
        ],
        "rules": [],
    }
    if extra:
        cfg.update(extra)
    return yaml.safe_dump(cfg, allow_unicode=True).encode("utf-8")


class InfoNodeMarkers(unittest.TestCase):
    def test_device_limit_placeholder_is_info_node(self):
        self.assertTrue(subscription.is_info_node("使用的设备过多"))
        self.assertTrue(subscription.is_info_node("设备数超限"))
        self.assertTrue(subscription.is_info_node("剩余流量：112.68 GB"))

    def test_real_node_is_not_info_node(self):
        self.assertFalse(subscription.is_info_node("🇸🇬新加坡01-0.1倍 | 电信联通推荐"))


class PlaceholderOnlySubscription(unittest.TestCase):
    """有 proxies 但全是占位节点 = 机场软拒绝，必须在存缓存之前抛出。"""

    def test_raises_with_reason(self):
        raw = _raw([{"name": "使用的设备过多", "type": "ss",
                     "server": "127.0.0.1", "port": 1}])
        with self.assertRaises(subscription.SubscriptionError) as cm:
            subscription.parse(raw)
        msg = str(cm.exception)
        self.assertIn("没有可用节点", msg)
        self.assertIn("设备过多", msg)

    def test_real_nodes_pass(self):
        raw = _raw([
            {"name": "A", "type": "ss", "server": "1.1.1.1", "port": 443},
            {"name": "B", "type": "ss", "server": "1.1.1.2", "port": 443},
        ])
        self.assertEqual(len(subscription.parse(raw)["proxies"]), 2)

    def test_placeholder_mixed_with_real_nodes_still_parses(self):
        # 有真节点就说明订阅是好的，占位节点交给 normalize 剔
        raw = _raw([
            {"name": "剩余流量：100 GB", "type": "ss", "server": "1.1.1.1", "port": 1},
            {"name": "A", "type": "ss", "server": "1.1.1.1", "port": 443},
        ])
        self.assertEqual(len(subscription.parse(raw)["proxies"]), 2)

    def test_providers_form_still_allowed(self):
        # proxy-providers 形态本来就没有内联节点，不能因此报错
        cfg = subscription.parse(_raw(
            [], extra={"proxy-providers": {"p": {"type": "http", "url": "http://x"}}}))
        self.assertEqual(cfg["proxies"], [])


class NormalizeEmpty(unittest.TestCase):
    def test_all_placeholder_rejected(self):
        with self.assertRaises(subscription.SubscriptionError) as cm:
            subscription.normalize({
                "proxies": [{"name": "使用的设备过多", "type": "ss",
                             "server": "1.1.1.1", "port": 1}],
                "proxy-groups": [{"name": "主组", "type": "select", "proxies": ["DIRECT"]}],
                "rules": [],
            })
        self.assertIn("没有可用节点", str(cm.exception))
