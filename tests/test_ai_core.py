# -*- coding: utf-8 -*-
"""出口画像 / 服务探针 / 环境自洽 的回归。

这三块是全产品的地基：画像错了 → 锁错 IP；探针判错 → 把好的节点换掉；
自洽检查漏了 → IP 锁得再死也白搭。所以矩阵要一条条钉住。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from vpntray import aiconsist, ai_exitmap, aiprobe  # noqa: E402


class ParseTrace(unittest.TestCase):
    def test_basic(self):
        text = "fl=1a\nip=146.235.17.47\nts=1\nloc=SG\ncolo=SIN\n"
        d = ai_exitmap.parse_trace(text)
        self.assertEqual(d["ip"], "146.235.17.47")
        self.assertEqual(d["loc"], "SG")
        self.assertEqual(d["colo"], "SIN")

    def test_garbage(self):
        self.assertEqual(ai_exitmap.parse_trace(""), {})
        self.assertEqual(ai_exitmap.parse_trace("<html>nope</html>"), {})


class _FakeAPI:
    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    def select(self, group, name):
        if name in self.fail:
            raise RuntimeError("selector 拒绝")
        self.calls.append((group, name))


class BuildMap(unittest.TestCase):
    def _probe(self, seq):
        it = iter(seq)
        return lambda: next(it, None)

    def test_cluster_by_ip(self):
        api = _FakeAPI()
        probe = self._probe([{"ip": "1.1.1.1", "loc": "JP"},
                             {"ip": "1.1.1.1", "loc": "JP"},
                             {"ip": "2.2.2.2", "loc": "US"}])
        m = ai_exitmap.build(["a", "b", "c"], api, 7891, group="G",
                             probe=probe, settle=0)
        self.assertEqual(sorted(m["exits"]), ["1.1.1.1", "2.2.2.2"])
        self.assertEqual(m["exits"]["1.1.1.1"]["nodes"], ["a", "b"])
        self.assertEqual(m["node_map"]["c"], "2.2.2.2")
        self.assertEqual(m["nodes_ok"], 3)
        self.assertEqual(api.calls, [("G", "a"), ("G", "b"), ("G", "c")])

    def test_probe_none_is_failed(self):
        api = _FakeAPI()
        m = ai_exitmap.build(["a"], api, 7891, group="G",
                             probe=lambda: None, settle=0)
        self.assertEqual(m["failed"].get("a"), "出口不可测")
        self.assertEqual(m["exits"], {})

    def test_switch_error_is_failed(self):
        api = _FakeAPI(fail={"b"})
        m = ai_exitmap.build(["b"], api, 7891, group="G",
                             probe=lambda: {"ip": "1.1.1.1"}, settle=0)
        self.assertIn("切换失败", m["failed"]["b"])

    def test_budget_exhausted(self):
        api = _FakeAPI()
        en = {"n": 0}

        def probe():
            en["n"] += 1
            return {"ip": f"9.9.9.{en['n']}"}
        m = ai_exitmap.build(["a", "b", "c"], api, 7891, group="G",
                             probe=probe, settle=0, budget_s=0.0000001)
        self.assertTrue(all("超预算" in v for v in m["failed"].values()))

    def test_pool_and_lookup(self):
        m = {"exits": {"1.1.1.1": {"ip": "1.1.1.1", "loc": "JP", "nodes": ["a", "b"]}},
             "node_map": {"a": "1.1.1.1", "b": "1.1.1.1"}}
        self.assertEqual(ai_exitmap.pool(m, "1.1.1.1"), ["a", "b"])
        self.assertEqual(ai_exitmap.pool(m, "3.3.3.3"), [])
        self.assertEqual(ai_exitmap.pool(None, "1.1.1.1"), [])
        self.assertEqual(ai_exitmap.ip_of(m, "a"), "1.1.1.1")
        self.assertEqual(ai_exitmap.ip_of(m, "zz"), "")
        self.assertEqual(ai_exitmap.loc_of(m, "1.1.1.1"), "JP")

    def test_rank_pool_order(self):
        m = {"exits": {"1.1.1.1": {"nodes": ["a", "b", "c"]}},
             "node_map": {"a": "1.1.1.1", "b": "1.1.1.1", "c": "1.1.1.1"}}
        # current 优先，其余按延迟升序
        got = ai_exitmap.rank_pool(m, "1.1.1.1", {"a": 500, "b": 80, "c": 300}, current="c")
        self.assertEqual(got[0], "c")
        self.assertEqual(got[1:], ["b", "a"])

    def test_freshness(self):
        self.assertTrue(ai_exitmap.freshness(None)["stale"])
        self.assertFalse(ai_exitmap.freshness({"built_at": 10 ** 12})["stale"])

    def test_save_load_roundtrip(self):
        old = ai_exitmap.EXITMAP
        with tempfile.TemporaryDirectory() as d:
            ai_exitmap.EXITMAP = Path(d) / "m.json"
            try:
                # 空 exits 的画像等于没建（load 返回 None），先存一个真的
                ai_exitmap.save({"version": 1, "exits": {"1.1.1.1": {"nodes": ["a"]}},
                                 "node_map": {"a": "1.1.1.1"}})
                self.assertEqual(ai_exitmap.load()["version"], 1)
                ai_exitmap.save({"version": 1, "exits": {}, "node_map": {}})
                self.assertIsNone(ai_exitmap.load())
            finally:
                ai_exitmap.EXITMAP = old
        # 文件不在 → None，不是空字典（调用方要能区分「没建过」和「建了但空」）。
        # 必须换到临时目录再断言：真实 data/ai_exitmap.json 是会被 tools/exitmap_scan.py
        # 写出来的，测试不能依赖「工作区里恰好没有画像」这种外部状态。
        with tempfile.TemporaryDirectory() as d:
            ai_exitmap.EXITMAP = Path(d) / "absent.json"
            try:
                self.assertNotIsInstance(ai_exitmap.load(), dict)
            finally:
                ai_exitmap.EXITMAP = old


class ProbeMatrix(unittest.TestCase):
    def test_rate_limited(self):
        self.assertEqual(aiprobe.classify_http(429), "rate_limited")

    def test_region_451(self):
        self.assertEqual(aiprobe.classify_http(451), "region_blocked")

    def test_region_text(self):
        self.assertEqual(
            aiprobe.classify_http(403, {}, "Sorry, this service is not available in your country"),
            "region_blocked")

    def test_challenge_header(self):
        self.assertEqual(aiprobe.classify_http(403, {"cf-mitigated": "challenge"}), "challenge")

    def test_challenge_body(self):
        self.assertEqual(aiprobe.classify_http(503, {}, "Just a moment... checking your browser"),
                         "challenge")

    def test_bare_403_is_challenge(self):
        self.assertEqual(aiprobe.classify_http(403, {}, ""), "challenge")

    def test_ok_codes(self):
        for code in (200, 204, 301, 302, 304, 401, 404):
            self.assertEqual(aiprobe.classify_http(code), "ok", code)

    def test_5xx(self):
        self.assertEqual(aiprobe.classify_http(502), "unreachable")

    def test_error_classification(self):
        import ssl
        self.assertEqual(aiprobe.classify_error(ssl.SSLError("EOF occurred")), "tls_blocked")
        self.assertEqual(aiprobe.classify_error(ConnectionResetError("10054")), "tls_blocked")
        self.assertEqual(aiprobe.classify_error(TimeoutError("timed out")), "unreachable")

    def test_worst_and_ready(self):
        self.assertEqual(aiprobe.worst({}), "unreachable")
        self.assertEqual(aiprobe.worst({"a": "ok", "b": "ok"}), "ok")
        self.assertEqual(aiprobe.worst({"a": "ok", "b": "challenge"}), "challenge")
        self.assertEqual(aiprobe.worst({"a": "ok", "b": "tls_blocked"}), "tls_blocked")
        self.assertTrue(aiprobe.ready({"a": "ok"}))
        self.assertFalse(aiprobe.ready({"a": "ok", "b": "challenge"}))
        self.assertFalse(aiprobe.ready({}))

    def test_services_declared(self):
        for k in ("openai", "anthropic", "gemini"):
            self.assertIn(k, aiprobe.SERVICES)
            self.assertTrue(aiprobe.SERVICES[k]["url"].startswith("https://"))

    def test_cache_roundtrip(self):
        old = aiprobe.CACHE
        with tempfile.TemporaryDirectory() as d:
            aiprobe.CACHE = Path(d) / "c.json"
            try:
                aiprobe.remember({"service": "openai", "state": "ok", "ts": 10 ** 12}, "1.1.1.1")
                self.assertEqual(aiprobe.cached("openai", "1.1.1.1", 600)["state"], "ok")
                self.assertIsNone(aiprobe.cached("openai", "2.2.2.2", 600))
                self.assertIsNone(aiprobe.cached("openai", "", 600))
            finally:
                aiprobe.CACHE = old


class Consist(unittest.TestCase):
    def _fp(self, **kw):
        base = {"offset": 9.0, "locale": "en-US", "ui_culture": "en-US", "cn_fonts": []}
        base.update(kw)
        return base

    def test_official_hosts(self):
        self.assertTrue(aiconsist.is_official("openai", "https://api.openai.com/v1"))
        self.assertTrue(aiconsist.is_official("anthropic", "https://claude.ai/cdn-cgi/trace"))
        self.assertTrue(aiconsist.is_official("anthropic", ""))
        self.assertFalse(aiconsist.is_official("openai", "https://evil-openai.com"))

    def test_read_base_url(self):
        got = aiconsist.read_base_url("anthropic", {"ANTHROPIC_BASE_URL": "https://relay.x.com/v1"})
        self.assertEqual(got["key"], "ANTHROPIC_BASE_URL")
        self.assertFalse(got["official"])
        self.assertEqual(aiconsist.read_base_url("anthropic", {})["url"], "")

    def test_relay_is_block(self):
        res = aiconsist.check("anthropic", "JP", fp=self._fp(),
                              env={"ANTHROPIC_BASE_URL": "https://relay.example.com"})
        self.assertFalse(res["ok"])
        self.assertTrue(any(i["key"] == "base_url" and i["level"] == "block"
                            for i in res["items"]))

    def test_utc8_exit_warned(self):
        res = aiconsist.check("anthropic", "SG", fp=self._fp(offset=8.0), env={})
        tz = [i for i in res["items"] if i["key"] == "tz"]
        self.assertEqual(tz[0]["level"], "warn")
        self.assertIn("UTC+8", tz[0]["title"])

    def test_tz_mismatch_gives_action(self):
        res = aiconsist.check("anthropic", "JP", fp=self._fp(offset=8.0), env={})
        tz = [i for i in res["items"] if i["key"] == "tz"][0]
        self.assertEqual(tz["action"], "align_tz")

    def test_aligned_is_info(self):
        res = aiconsist.check("anthropic", "JP", fp=self._fp(offset=9.0), env={})
        self.assertTrue(res["ok"])
        self.assertEqual(res["warnings"], [])

    def test_chinese_lang_warned(self):
        res = aiconsist.check("anthropic", "JP", fp=self._fp(offset=9.0, locale="zh-CN"), env={})
        self.assertTrue(any(i["key"] == "lang" and i["level"] == "warn" for i in res["items"]))

    def test_fonts_only_info(self):
        res = aiconsist.check("anthropic", "JP",
                              fp=self._fp(offset=9.0, cn_fonts=["msyh.ttc"]), env={})
        f = [i for i in res["items"] if i["key"] == "fonts"][0]
        self.assertEqual(f["level"], "info")

    def test_apply_rejects_unknown(self):
        ok, msg = aiconsist.apply("nope")
        self.assertFalse(ok)
        self.assertIn("没有可执行的动作", msg)

    def test_apply_utc8_refuses(self):
        ok, msg = aiconsist.apply("align_tz", "SG")
        self.assertFalse(ok)
        self.assertIn("UTC+8", msg)


if __name__ == "__main__":
    unittest.main()
