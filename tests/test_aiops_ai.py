# -*- coding: utf-8 -*-
"""aiops 里的 AI 档案工具（1.4.0）。

App 侧逻辑已在 test_ai_profiles / test_ai_routes 覆盖，这里只守两件事：
1. 工具确实注册了、级别对（long 工具要让 AI 知道它会排队几分钟）；
2. 参数收敛到位 —— 外部 AI 塞进来的 locked_ip 之类的键必须在进 App 之前被丢掉。
"""
from __future__ import annotations

from vpntray import aiops

AI_TOOLS = ("ai.profiles", "ai.profile.save", "ai.profile.delete", "ai.profile.lock",
            "ai.profile.unlock", "ai.exitmap", "ai.exitmap.build", "ai.consist",
            "ai.consist.apply", "ai.sticky")


class _App:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.state = {"view": "simple", "sticky": True, "building": False,
                      "profiles": [{"id": "claude-main", "locked_ip": "203.0.113.7"}],
                      "exitmap": {"exists": True, "exits": 12, "nodes_ok": 55, "failed": 0}}
        self.save_result = (True, "")
        self.lock_result = (True, "")

    def ai_state(self):
        return dict(self.state)

    def ai_profile_save(self, patch):
        self.calls.append(("save", patch))
        return self.save_result

    def ai_profile_delete(self, pid):
        self.calls.append(("delete", pid))
        return (True, "")

    def ai_profile_lock(self, pid, ip):
        self.calls.append(("lock", pid, ip))
        return self.lock_result

    def ai_profile_unlock(self, pid, why):
        self.calls.append(("unlock", pid, why))
        return (True, "")

    def ai_exitmap_build(self):
        self.calls.append(("build",))
        return {"ok": True, "queued": 55, "group": "🚀节点选择"}

    def ai_consist(self, pid=""):
        self.calls.append(("consist", pid))
        return {"score": 78, "loc": "SG", "items": []}

    def ai_consist_apply(self, action, pid=""):
        self.calls.append(("apply", action, pid))
        return (True, "已对齐到 UTC-3")

    def ai_sticky_set(self, on):
        self.calls.append(("sticky", on))
        return (True, "")


def call(name, args=None, app=None):
    app = app or _App()
    fn = aiops._HANDLERS[name]
    return app, fn(app, args or {})


# ────────────────────────── 注册 ──────────────────────────
class TestRegistration:
    def test_ten_tools_present(self):
        for n in AI_TOOLS:
            assert n in aiops.TOOLS, n
            assert n in aiops._HANDLERS, n

    def test_levels(self):
        assert aiops.TOOLS["ai.profiles"]["level"] == "read"
        assert aiops.TOOLS["ai.exitmap"]["level"] == "read"
        assert aiops.TOOLS["ai.profile.save"]["level"] == "write"
        assert aiops.TOOLS["ai.consist.apply"]["level"] == "full"

    def test_build_marks_long(self):
        # 遍历节点要几分钟：AI 必须知道这是排队工具，不能等结果
        assert aiops.TOOLS["ai.exitmap.build"]["long"] is True
        assert aiops.TOOLS["ai.profile.save"]["long"] is False

    def test_every_tool_has_desc_and_params(self):
        for n in AI_TOOLS:
            t = aiops.TOOLS[n]
            assert t["desc"] and t["title"]
            assert isinstance(t["params"], dict)


# ────────────────────────── 读 ──────────────────────────
class TestRead:
    def test_profiles(self):
        _, out = call("ai.profiles")
        assert out["ok"] is True
        assert out["profiles"][0]["id"] == "claude-main"
        assert out["exitmap"]["exits"] == 12

    def test_exitmap(self):
        _, out = call("ai.exitmap")
        assert out["ok"] is True and out["exitmap"]["nodes_ok"] == 55

    def test_consist(self):
        app, out = call("ai.consist", {"id": "CLAUDE-MAIN"})
        assert out["consist"]["score"] == 78
        assert app.calls[-1] == ("consist", "claude-main")     # id 统一小写


# ────────────────────────── 写：参数收敛 ──────────────────────────
class TestProfileSave:
    def test_whitelist_only(self):
        app, out = call("ai.profile.save", {
            "id": "Claude-Main", "service": "anthropic", "name": "主号",
            "locked_ip": "6.6.6.6",           # 想绕过 lock 流程：必须被丢掉
            "ip_pool": ["n1"], "drift_log": [1], "purity_floor": "85",
        })
        assert out["ok"] is True
        patch = app.calls[-1][1]
        assert patch == {"id": "claude-main", "service": "anthropic", "name": "主号",
                         "purity_floor": 85}

    def test_accepts_nested_profile(self):
        app, _ = call("ai.profile.save", {"profile": {"service": "openai", "name": "GPT"}})
        assert app.calls[-1][1] == {"service": "openai", "name": "GPT"}

    def test_floor_out_of_range_falls_back(self):
        # _i 不做区间猜测：999 回落到默认 60，而不是悄悄夹成 100
        app, _ = call("ai.profile.save", {"id": "x", "purity_floor": 999})
        assert app.calls[-1][1]["purity_floor"] == 60
        app, _ = call("ai.profile.save", {"id": "x", "purity_floor": "85"})
        assert app.calls[-1][1]["purity_floor"] == 85

    def test_empty_refused(self):
        app, out = call("ai.profile.save", {})
        assert out["ok"] is False and "service" in out["error"]
        assert app.calls == []

    def test_failure_note_becomes_error(self):
        app = _App()
        app.save_result = (False, "id 只能是 a-z0-9_-")
        _, out = call("ai.profile.save", {"id": "大写"}, app)
        assert out["ok"] is False and "a-z0-9" in out["error"]


class TestLockUnlock:
    def test_lock_auto_ip(self):
        app, _ = call("ai.profile.lock", {"id": "claude-main"})
        assert app.calls[-1] == ("lock", "claude-main", "")

    def test_lock_explicit_ip(self):
        app, _ = call("ai.profile.lock", {"id": "claude-main", "ip": " 1.2.3.4 "})
        assert app.calls[-1] == ("lock", "claude-main", "1.2.3.4")

    def test_lock_conflict_surfaces(self):
        app = _App()
        app.lock_result = (False, "已经锁在 1.1.1.1，要改请先解锁")
        _, out = call("ai.profile.lock", {"id": "claude-main"}, app)
        assert out["ok"] is False and "先解锁" in out["error"]

    def test_missing_id(self):
        for name in ("ai.profile.lock", "ai.profile.unlock", "ai.profile.delete"):
            app, out = call(name, {})
            assert out["ok"] is False and "id" in out["error"]
            assert app.calls == []


# ────────────────────────── 画像 / 环境 ──────────────────────────
class TestBuildAndConsist:
    def test_build_passes_through(self):
        _, out = call("ai.exitmap.build")
        assert out["ok"] is True and out["queued"] == 55

    def test_apply_rejects_unknown_action(self):
        app, out = call("ai.consist.apply", {"action": "reboot"})
        assert out["ok"] is False and "align_tz" in out["error"]
        assert app.calls == []

    def test_apply_ok(self):
        app, out = call("ai.consist.apply", {"action": "align_tz", "id": "claude-main"})
        assert out["ok"] is True and "UTC-3" in out["message"]
        assert app.calls[-1] == ("apply", "align_tz", "claude-main")


class TestSticky:
    def test_off(self):
        app, _ = call("ai.sticky", {"on": False})
        assert app.calls[-1] == ("sticky", False)

    def test_default_on(self):
        app, _ = call("ai.sticky")
        assert app.calls[-1] == ("sticky", True)
