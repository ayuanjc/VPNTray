# -*- coding: utf-8 -*-
"""AI 环境变量清理回归（1.4.3）。

朋友机器上退出 VPNTray 后连不上网：退出只还原了 WinINET 系统代理，
但以前写进 HKCU\Environment 的 HTTP_PROXY / HTTPS_PROXY / NO_PROXY 还
指着已经关闭的 127.0.0.1:7891。Node / Python / git / Codex 读环境变量，
于是一退 VPNTray 就集体连接死端口。
"""
import json
import pathlib
import shutil
import tempfile

from vpntray import aienv, paths
from vpntray.app import App


class _FakeRegistry:
    def __init__(self, env=None):
        self.env = dict(env or {})
        self.writes = []

    def read(self, keys=None):
        names = aienv.PROXY_KEYS + (aienv.NO_PROXY_KEY,) if keys is None else tuple(keys)
        return {k: self.env[k] for k in names if k in self.env}

    def write(self, values):
        self.writes.append(dict(values))
        for k, v in values.items():
            if v == "":
                self.env.pop(k, None)
            else:
                self.env[k] = v
        return ""


class _Sandbox:
    def __init__(self, env=None):
        self.reg = _FakeRegistry(env)
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="vpn-aienv-"))

    def __enter__(self):
        self._old_data = paths.DATA
        self._old_read = aienv._read_env
        self._old_write = aienv._write_env
        paths.DATA = self.tmp
        aienv._read_env = self.reg.read
        aienv._write_env = self.reg.write
        return self

    def __exit__(self, *exc):
        aienv._read_env = self._old_read
        aienv._write_env = self._old_write
        paths.DATA = self._old_data
        shutil.rmtree(self.tmp, ignore_errors=True)


def test_is_our_proxy_matches_only_loopback_port():
    assert aienv._is_our_proxy("http://127.0.0.1:7891", 7891)
    assert aienv._is_our_proxy("127.0.0.1:7891", 7891)
    assert aienv._is_our_proxy("http://localhost:7891/", 7891)
    assert aienv._is_our_proxy("http://[::1]:7891", 7891)
    assert not aienv._is_our_proxy("http://127.0.0.1:7897", 7891)
    assert not aienv._is_our_proxy("http://10.0.0.1:7891", 7891)
    assert not aienv._is_our_proxy("", 7891)


def test_cleanup_on_exit_removes_only_our_port_without_backup():
    env = {
        "HTTPS_PROXY": "http://127.0.0.1:7891",
        "HTTP_PROXY": "http://127.0.0.1:7897",
        "https_proxy": "http://localhost:7891/",
        "ALL_PROXY": "http://127.0.0.1:7891",
        "NO_PROXY": "localhost,127.0.0.1",
    }
    with _Sandbox(env) as sb:
        res = aienv.cleanup_on_exit(7891)
        assert res["ok"] and res["changed"]
        assert "HTTPS_PROXY" not in sb.reg.env
        assert "https_proxy" not in sb.reg.env
        assert "ALL_PROXY" not in sb.reg.env
        # 用户自己的 7897 代理不能被误删
        assert sb.reg.env["HTTP_PROXY"] == "http://127.0.0.1:7897"
        assert sb.reg.env["NO_PROXY"] == "localhost,127.0.0.1"


def test_cleanup_restores_backup_but_drops_stale_dead_value():
    env = {
        "HTTPS_PROXY": "http://127.0.0.1:7891",
        "HTTP_PROXY": "http://127.0.0.1:7891",
        "NO_PROXY": "localhost,127.0.0.1,*.local",
    }
    with _Sandbox(env) as sb:
        backup = {
            "env": {
                "HTTPS_PROXY": "http://10.0.0.8:8080",
                "HTTP_PROXY": "http://127.0.0.1:7891",
                "NO_PROXY": "localhost",
            },
            "port": 7891,
        }
        (sb.tmp / aienv.BACKUP_NAME).write_text(json.dumps(backup), encoding="utf-8")
        res = aienv.cleanup_on_exit(7891)
        assert res["ok"] and res["changed"]
        assert sb.reg.env["HTTPS_PROXY"] == "http://10.0.0.8:8080"
        # 旧备份里如果本身就是死端口，不能原样装回去
        assert "HTTP_PROXY" not in sb.reg.env
        assert sb.reg.env["NO_PROXY"] == "localhost"
        assert not (sb.tmp / aienv.BACKUP_NAME).exists()


def test_cleanup_without_ours_is_noop():
    with _Sandbox({"HTTPS_PROXY": "http://10.1.1.1:8080"}) as sb:
        res = aienv.clear(7891)
        assert res["ok"] and not res["changed"] and res["removed"] == []
        assert sb.reg.writes == []


def test_apply_then_exit_cleanup_roundtrip():
    with _Sandbox({"HTTPS_PROXY": "http://10.0.0.1:8080", "NO_PROXY": "localhost"}) as sb:
        res = aienv.apply(7891)
        assert res["ok"]
        assert sb.reg.env["HTTPS_PROXY"] == "http://127.0.0.1:7891"
        assert sb.reg.env["http_proxy"] == "http://127.0.0.1:7891"
        assert (sb.tmp / aienv.BACKUP_NAME).exists()
        res2 = aienv.cleanup_on_exit(7891)
        assert res2["ok"] and res2["changed"]
        assert sb.reg.env["HTTPS_PROXY"] == "http://10.0.0.1:8080"
        assert sb.reg.env["NO_PROXY"] == "localhost"
        for k in ("HTTP_PROXY", "https_proxy", "http_proxy", "ALL_PROXY", "all_proxy"):
            assert k not in sb.reg.env
        assert not (sb.tmp / aienv.BACKUP_NAME).exists()


def test_corrupt_backup_still_cleans_loopback():
    with _Sandbox({"HTTPS_PROXY": "http://127.0.0.1:7891"}) as sb:
        (sb.tmp / aienv.BACKUP_NAME).write_text("not json", encoding="utf-8")
        res = aienv.cleanup_on_exit(7891)
        assert res["ok"] and res["changed"]
        assert "HTTPS_PROXY" not in sb.reg.env


def test_app_cleanup_hook_uses_mixed_port():
    called = []
    old = aienv.cleanup_on_exit
    aienv.cleanup_on_exit = lambda port: called.append(port) or {"ok": True}
    try:
        class _FakeApp:
            settings = {"mixed_port": 7892}
        App._cleanup_proxy_env(_FakeApp(), "退出时")
    finally:
        aienv.cleanup_on_exit = old
    assert called == [7892]
