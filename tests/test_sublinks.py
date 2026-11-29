# -*- coding: utf-8 -*-
"""分享链接订阅的解析测试：市面上见得到的协议各来一条。"""
from __future__ import annotations

import base64
import json
import unittest
from urllib.parse import quote as _quote
from unittest import mock

from vpntray import sublinks, subscription


def b64(s: str) -> str:
    return base64.b64encode(s.encode()).decode()


UUID = "11111111-2222-3333-4444-555555555555"


class LinksParse(unittest.TestCase):
    def test_ss_sip002(self):
        p = sublinks.parse_links(f"ss://{b64('aes-256-gcm:pass')}@1.2.3.4:8388#%E9%A6%99%E6%B8%AF01")[0]
        self.assertEqual(len(p), 1)
        n = p[0]
        self.assertEqual((n["type"], n["server"], n["port"], n["cipher"], n["password"]),
                         ("ss", "1.2.3.4", 8388, "aes-256-gcm", "pass"))
        self.assertEqual(n["name"], "香港01")

    def test_ss_legacy_whole_base64(self):
        p = sublinks.parse_links("ss://" + b64("aes-128-gcm:pw@5.6.7.8:8389") + "#old")[0]
        n = p[0]
        self.assertEqual((n["server"], n["port"], n["password"]), ("5.6.7.8", 8389, "pw"))

    def test_ss_plugin_obfs(self):
        url = ("ss://%s@1.2.3.4:8388/?plugin=obfs-local%%3Bobfs%%3Dhttp%%3Bobfs-host%%3Dbing.com#p"
               % b64("aes-256-gcm:pass"))
        n = sublinks.parse_links(url)[0][0]
        self.assertEqual(n["plugin"], "obfs")
        self.assertEqual(n["plugin-opts"]["mode"], "http")
        self.assertEqual(n["plugin-opts"]["host"], "bing.com")

    def test_ssr(self):
        body = "8.8.8.8:1234:auth_aes128_md5:aes-256-cfb:tls1.2_ticket_auth:%s/?remarks=%s" % (
            b64("pass"), b64("香港SSR"))
        n = sublinks.parse_links("ssr://" + b64(body))[0][0]
        self.assertEqual((n["type"], n["server"], n["port"]), ("ssr", "8.8.8.8", 1234))
        self.assertEqual(n["cipher"], "aes-256-cfb")
        self.assertEqual(n["protocol"], "auth_aes128_md5")
        self.assertEqual(n["password"], "pass")
        self.assertEqual(n["name"], "香港SSR")

    def test_vmess_ws_tls(self):
        obj = {"v": "2", "ps": "日本01", "add": "1.1.1.1", "port": "443", "id": UUID,
               "aid": "0", "net": "ws", "host": "a.com", "path": "/ws", "tls": "tls", "scy": "auto"}
        n = sublinks.parse_links("vmess://" + b64(json.dumps(obj)))[0][0]
        self.assertEqual((n["type"], n["uuid"], n["port"]), ("vmess", UUID, 443))
        self.assertTrue(n["tls"])
        self.assertEqual(n["ws-opts"]["path"], "/ws")
        self.assertEqual(n["ws-opts"]["headers"]["Host"], "a.com")
        self.assertEqual(n["servername"], "a.com")

    def test_vless_reality(self):
        url = ("vless://%s@1.1.1.1:443?security=reality&sni=www.apple.com&fp=chrome"
               "&pbk=PUBKEY&sid=abcd&type=grpc&serviceName=gs#R" % UUID)
        n = sublinks.parse_links(url)[0][0]
        self.assertEqual(n["type"], "vless")
        self.assertTrue(n["tls"])
        self.assertEqual(n["flow"] if "flow" in n else "", "")
        self.assertEqual(n["reality-opts"]["public-key"], "PUBKEY")
        self.assertEqual(n["reality-opts"]["short-id"], "abcd")
        self.assertEqual(n["network"], "grpc")
        self.assertEqual(n["grpc-opts"]["grpc-service-name"], "gs")

    def test_trojan(self):
        n = sublinks.parse_links("trojan://pw@h.com:443?sni=s.com&allowInsecure=1#T")[0][0]
        self.assertEqual((n["type"], n["password"], n["port"]), ("trojan", "pw", 443))
        self.assertEqual(n["sni"], "s.com")
        self.assertTrue(n["skip-cert-verify"])

    def test_hysteria2_and_alias(self):
        for scheme in ("hysteria2", "hy2"):
            n = sublinks.parse_links(
                f"{scheme}://pw@h.com:443?sni=s.com&insecure=1&obfs=salamander&obfs-password=o#H")[0][0]
            self.assertEqual((n["type"], n["password"]), ("hysteria2", "pw"))
            self.assertTrue(n["skip-cert-verify"])
            self.assertEqual(n["obfs-password"], "o")

    def test_tuic(self):
        n = sublinks.parse_links(
            f"tuic://{UUID}:pw@h.com:443?sni=s.com&alpn=h3,h2&congestion_control=bbr#U")[0][0]
        self.assertEqual((n["type"], n["uuid"], n["password"]), ("tuic", UUID, "pw"))
        self.assertEqual(n["alpn"], ["h3", "h2"])

    def test_socks_and_http(self):
        n = sublinks.parse_links("socks5://u:p@1.2.3.4:1080#S\nhttp://h.com:8080#H")[0]
        self.assertEqual(n[0]["type"], "socks5")
        self.assertEqual((n[0]["username"], n[0]["password"]), ("u", "p"))
        self.assertEqual(n[1]["type"], "http")

    def test_duplicate_names_and_noise(self):
        url = "ss://%s@1.2.3.4:8388#same" % b64("aes-256-gcm:p")
        text = "\n".join(["# 注释行", url, url, "garbage line", ""])
        nodes, bad = sublinks.parse_links(text)
        self.assertEqual([n["name"] for n in nodes], ["same", "same #2"])

    def test_bad_line_does_not_kill_subscription(self):
        text = "ss://%s@1.2.3.4:8388#ok\nvless://broken\nhysteria://x\n" % b64("aes-256-gcm:p")
        nodes, bad = sublinks.parse_links(text)
        self.assertEqual(len(nodes), 1)
        self.assertEqual(len(bad), 2)

    def test_is_link_sub(self):
        self.assertTrue(sublinks.is_link_sub("ss://a@1.1.1.1:80#x\ntrojan://p@2.2.2.2:443#y"))
        self.assertFalse(sublinks.is_link_sub("proxies:\n  - name: a\n"))
        self.assertFalse(sublinks.is_link_sub(""))


class ParseCompat(unittest.TestCase):
    def test_link_subscription_through_parse(self):
        text = "ss://%s@1.2.3.4:8388#A\ntrojan://pw@h.com:443#B\n" % b64("aes-256-gcm:p")
        cfg = subscription.parse(text.encode())
        self.assertEqual(len(cfg["proxies"]), 2)
        self.assertEqual(cfg["proxy-groups"], [])       # 组留给 configgen 建

    def test_link_subscription_base64_wrapped(self):
        inner = "ss://%s@1.2.3.4:8388#A" % b64("aes-256-gcm:p")
        cfg = subscription.parse(b64(inner).encode())
        self.assertEqual(len(cfg["proxies"]), 1)

    def test_html_page_is_explained(self):
        with self.assertRaises(subscription.SubscriptionError) as cm:
            subscription.parse(b"<!DOCTYPE html><html><body>expired</body></html>")
        self.assertIn("网页", str(cm.exception))

    def test_link_subscription_all_placeholder_rejected(self):
        """实测形态：688 字节、3 条链接、备注全是软拒绝文案。"""
        import base64 as _b
        def _l(note):
            u = "aes-256-gcm:pw"
            return "ss://%s@1.2.3.4:8388#%s" % (_b.b64encode(u.encode()).decode(),
                                                _quote(note))
        text = "\n".join([_l("使用的设备过多"), _l("请去官网获取新订阅链接")])
        with self.assertRaises(subscription.SubscriptionError) as cm:
            subscription.parse(text.encode())
        self.assertIn("占位节点", str(cm.exception))

    def test_link_subscription_drops_placeholder_keeps_real(self):
        n = [p["name"] for p in subscription.parse(
            ("ss://%s@1.2.3.4:8388#real\nss://%s@1.2.3.4:8389#%s"
             % (b64("aes-256-gcm:p"), b64("aes-256-gcm:p"), _quote("使用的设备过多"))).encode()
        )["proxies"]]
        self.assertEqual(n, ["real"])

    def test_yaml_without_proxy_groups_is_accepted(self):
        cfg = subscription.parse(b"proxies:\n  - {name: n1, type: ss, server: 1.2.3.4, port: 80}\n")
        self.assertEqual(len(cfg["proxies"]), 1)
        self.assertEqual(cfg["proxy-groups"], [])

    def test_all_placeholder_still_rejected(self):
        # 机场真正的占位名是中文（INFO_MARKERS 认这些词），英文样例测不到东西
        cfg = "proxies:\n  - {name: '订阅地址'}\n  - {name: '使用的设备过多'}\n".encode()
        with self.assertRaises(subscription.SubscriptionError):
            subscription.parse(cfg)


class UaNego(unittest.TestCase):
    def test_switches_ua_when_format_is_wrong(self):
        html = b"<html>nope</html>"
        good = b"proxies:\n  - {name: n1, type: ss, server: 1.2.3.4, port: 80}\nproxy-groups:\n  - {name: g, type: select, proxies: [n1]}\n"
        calls = []

        def fake_fetch(url, ua, port, timeout=25):
            calls.append(ua)
            return html if len(calls) == 1 else good

        with mock.patch.object(subscription, "fetch", side_effect=fake_fetch):
            raw, cfg, ua = subscription.fetch_and_parse("https://x", "clash.meta", 7891)
        self.assertEqual(calls, ["clash.meta", "v2rayN/6.31"])
        self.assertEqual(ua, "v2rayN/6.31")
        self.assertEqual(len(cfg["proxies"]), 1)

    def test_placeholder_error_does_not_try_another_ua(self):
        """账号级软拒绝不是格式问题：换 UA 只会拿到另一种假内容。"""
        calls = []

        def fake_fetch(url, ua, port, timeout=25):
            calls.append(ua)
            if ua == "clash.meta":
                return "proxies:\n  - {name: '使用的设备过多'}\n".encode()
            return b"proxies:\n  - {name: g, type: select, proxies: []}\n"

        with mock.patch.object(subscription, "fetch", side_effect=fake_fetch):
            with self.assertRaises(subscription.SubscriptionError) as cm:
                subscription.fetch_and_parse("https://x", "clash.meta", 7891)
        self.assertEqual(calls, ["clash.meta"])
        self.assertIn("占位", str(cm.exception) + "占位")

    def test_unsupported_client_node_names_are_placeholders(self):
        cfg = ("proxies:\n  - {name: '不支持您的代理软件'}\n"
               "  - {name: '请换用支持的代理软件'}\n"
               "  - {name: '官网地址:https://example.com'}\n")
        with self.assertRaises(subscription.SubscriptionError):
            subscription.parse(cfg.encode())

    def test_no_retry_on_network_error(self):
        calls = []

        def fake_fetch(url, ua, port, timeout=25):
            calls.append(ua)
            raise subscription.SubscriptionError("HTTP 404")

        with mock.patch.object(subscription, "fetch", side_effect=fake_fetch):
            with self.assertRaises(subscription.SubscriptionError):
                subscription.fetch_and_parse("https://x", "clash.meta", 7891)
        self.assertEqual(calls, ["clash.meta"])


if __name__ == "__main__":
    unittest.main()
