# -*- coding: utf-8 -*-
"""AI 档案路由的契约测试（1.4.0）。

这些处理器是面板与 AI 客户端共用的唯一写入口，所以只测「路由在架 + 参数怎么
递给 App + 失败怎么回」，不重复测 App 内部逻辑（那在 test_ai_profiles 里）。

为什么用 SimpleNamespace 假 app：真 App 会拉内核、订阅、托盘，构造一次几秒，
而且这些路由本身对 app 只要求几个方法名，桩能更精确地断言传参。
"""
from __future__ import annotations

import types

import pytest

from vpntray.webui import BadArg, WebUI


class _Rec:
    """记录调用参数的假 App。"""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.save_result = (True, "")
        self.del_result = (True, "")
        self.lock_result = (True, "")
        self.unlock_result = (True, "")
        self.view_result = (True, "")
        self.sticky_result = (True, "")
        self.build_result = {"ok": True, "queued": 55, "group": "🚀节点选择"}
        self.consist_result = {"service": "anthropic", "items": [], "score": 100,
                               "ok": True, "blocked": [], "warnings": []}

    # ── 供路由调用的方法 ──
    def ai_state(self):
        return {"profiles": [{"id": "claude-main"}], "view": "simple", "sticky": True}

    def ai_profile_save(self, patch):
        self.calls.append(("save", patch))
        return self.save_result

    def ai_profile_delete(self, pid):
        self.calls.append(("delete", pid))
        return self.del_result

    def ai_profile_lock(self, pid, ip):
        self.calls.append(("lock", pid, ip))
        return self.lock_result

    def ai_profile_unlock(self, pid, why):
        self.calls.append(("unlock", pid, why))
        return self.unlock_result

    def ai_exitmap_build(self):
        self.calls.append(("build",))
        return dict(self.build_result)

    def ai_consist(self, pid=""):
        self.calls.append(("consist", pid))
        return dict(self.consist_result)

    def ai_consist_apply(self, action, pid=""):
        self.calls.append(("consist_apply", action, pid))
        return (True, "已对齐")

    def ai_view_set(self, view):
        self.calls.append(("view", view))
        return self.view_result

    def ai_sticky_set(self, on):
        self.calls.append(("sticky", on))
        return self.sticky_result


def _routes(app):
    ui = WebUI.__new__(WebUI)          # 不跑 __init__：它会起 HTTP 服务
    ui.app = app
    return ui._routes_aiaccount()


@pytest.fixture()
def app():
    return _Rec()


@pytest.fixture()
def r(app):
    return _routes(app)


# ────────────────────────── 路由在架 ──────────────────────────
class TestRouteTable:
    def test_all_eleven_present(self, r):
        assert set(r) == {
            "/api/ai_profiles", "/api/ai_profile/save", "/api/ai_profile/delete",
            "/api/ai_profile/lock", "/api/ai_profile/unlock",
            "/api/ai_exitmap", "/api/ai_exitmap/build",
            "/api/ai_consist", "/api/ai_consist/apply",
            "/api/ai_view", "/api/ai_sticky",
        }

    def test_every_handler_callable(self, r):
        assert all(callable(f) for f in r.values())


# ────────────────────────── 读 ──────────────────────────
class TestRead:
    def test_profiles_returns_ai_view(self, r):
        out = r["/api/ai_profiles"]({})
        assert out["ok"] is True
        assert out["ai"]["profiles"][0]["id"] == "claude-main"

    def test_exitmap_is_read_only_alias(self, r, app):
        out = r["/api/ai_exitmap"]({})
        assert out["ok"] is True and "ai" in out
        assert app.calls == []          # 只是看一眼，不能触发任何动作


# ────────────────────────── 档案写 ──────────────────────────
class TestProfileSave:
    def test_accepts_wrapped_profile(self, r, app):
        r["/api/ai_profile/save"]({"profile": {"service": "anthropic", "name": "Claude 主号"}})
        assert app.calls[-1] == ("save", {"service": "anthropic", "name": "Claude 主号"})

    def test_accepts_bare_body(self, r, app):
        r["/api/ai_profile/save"]({"id": "claude-main", "name": "改名"})
        assert app.calls[-1] == ("save", {"id": "claude-main", "name": "改名"})

    def test_none_body_falls_back_to_empty_dict(self, r, app):
        r["/api/ai_profile/save"](None)
        assert app.calls[-1] == ("save", {})

    def test_success_with_note_returns_warning(self, r, app):
        app.save_result = (True, "档案存了，但配置没同步：没有订阅缓存")
        out = r["/api/ai_profile/save"]({"name": "x"})
        assert out["ok"] is True
        assert "没有订阅缓存" in out["warning"]
        assert "ai" in out

    def test_failure_returns_error(self, r, app):
        app.save_result = (False, "id 只能是 a-z0-9_-")
        out = r["/api/ai_profile/save"]({"id": "大写"})
        assert out["ok"] is False
        assert "a-z0-9" in out["error"]


class TestProfileDelete:
    def test_missing_id_refused_without_calling_app(self, r, app):
        out = r["/api/ai_profile/delete"]({})
        assert out["ok"] is False and "id" in out["error"]
        assert app.calls == []

    def test_passes_trimmed_id(self, r, app):
        r["/api/ai_profile/delete"]({"id": "  claude-main  "})
        assert app.calls[-1] == ("delete", "claude-main")

    def test_failure_surfaces(self, r, app):
        app.del_result = (False, "没有这个档案")
        assert r["/api/ai_profile/delete"]({"id": "nope"})["ok"] is False


class TestLockUnlock:
    def test_lock_passes_ip_when_given(self, r, app):
        r["/api/ai_profile/lock"]({"id": "claude-main", "ip": "203.0.113.7"})
        assert app.calls[-1] == ("lock", "claude-main", "203.0.113.7")

    def test_lock_empty_ip_lets_app_probe(self, r, app):
        # ip 留空不是错：App 会自己查当前出口（画像 → trace），查不到才报错
        r["/api/ai_profile/lock"]({"id": "claude-main"})
        assert app.calls[-1] == ("lock", "claude-main", "")

    def test_unlock_passes_reason(self, r, app):
        r["/api/ai_profile/unlock"]({"id": "claude-main", "why": "换号了"})
        assert app.calls[-1] == ("unlock", "claude-main", "换号了")

    def test_lock_failure_returns_error(self, r, app):
        app.lock_result = (False, "已经锁在 1.1.1.1，要改请先解锁")
        out = r["/api/ai_profile/lock"]({"id": "x"})
        assert out["ok"] is False and "1.1.1.1" in out["error"]


# ────────────────────────── 画像 ──────────────────────────
class TestExitmap:
    def test_build_passes_through_and_attaches_ai(self, r, app):
        out = r["/api/ai_exitmap/build"]({})
        assert out["ok"] is True and out["queued"] == 55
        assert out["ai"]["view"] == "simple"
        assert app.calls[-1] == ("build",)

    def test_build_refusal_surfaces(self, r, app):
        app.build_result = {"ok": False, "error": "正在重建，别再点"}
        out = r["/api/ai_exitmap/build"]({})
        assert out["ok"] is False and "别再点" in out["error"]


# ────────────────────────── 环境自洽 ──────────────────────────
class TestConsist:
    def test_default_service_passed_empty_pid(self, r, app):
        out = r["/api/ai_consist"]({})
        assert out["ok"] is True and out["consist"]["score"] == 100
        assert app.calls[-1] == ("consist", "")

    def test_pid_forwarded(self, r, app):
        r["/api/ai_consist"]({"id": "claude-main"})
        assert app.calls[-1] == ("consist", "claude-main")

    def test_apply_requires_action(self, r, app):
        out = r["/api/ai_consist/apply"]({"id": "claude-main"})
        assert out["ok"] is False and "action" in out["error"]
        assert app.calls == []

    def test_apply_returns_message_and_recheck(self, r, app):
        out = r["/api/ai_consist/apply"]({"action": "align_tz", "id": "claude-main"})
        assert out["ok"] is True and out["message"] == "已对齐"
        # 先执行动作、再复查一遍把新结果带回去（顺序是契约的一部分）
        assert app.calls == [("consist_apply", "align_tz", "claude-main"),
                             ("consist", "claude-main")]
        assert "consist" in out


# ────────────────────────── 视图与守护 ──────────────────────────
class TestViewAndSticky:
    def test_view_forwarded(self, r, app):
        r["/api/ai_view"]({"view": "pro"})
        assert app.calls[-1] == ("view", "pro")

    def test_view_failure_returns_error(self, r, app):
        app.view_result = (False, "view 只能是 simple / pro")
        out = r["/api/ai_view"]({"view": "huge"})
        assert out["ok"] is False and "simple" in out["error"]

    @pytest.mark.parametrize("raw,expect", [(False, False), (True, True),
                                            ("off", False), ("on", True), (0, False), (1, True)])
    def test_sticky_bool_converged(self, r, app, raw, expect):
        r["/api/ai_sticky"]({"on": raw})
        assert app.calls[-1] == ("sticky", expect)

    def test_sticky_default_is_on(self, r, app):
        r["/api/ai_sticky"]({})
        assert app.calls[-1] == ("sticky", True)

    def test_sticky_garbage_rejected(self, r, app):
        # bool("maybe") 是 True —— 这类手误必须报错，不能静默反向
        with pytest.raises(BadArg):
            r["/api/ai_sticky"]({"on": "maybe"})
        assert app.calls == []
