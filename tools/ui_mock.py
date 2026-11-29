# -*- coding: utf-8 -*-
"""离线预览面板用的假后端：真 state + 假 ai_accounts。

为什么需要：AI 档案卡的渲染依赖 /api/state 里几十个字段，缺一个就可能白屏，
而这种错 printf 不出来、pytest 也抓不到。这里把**真实的 state**（从正在运行的
实例只读抓一份）和**编造的档案数据**拼起来，让前端在一个假后端的完整环境里跑，
一眼就能看出布局与 JS 有没有崩。

用法：python tools/ui_mock.py [端口]
"""
from __future__ import annotations

import json
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
LIVE = "http://127.0.0.1:7892/api/state"


def real_state() -> dict:
    ss = requests.Session()
    ss.trust_env = False
    try:
        r = ss.get(LIVE, timeout=5)
        return r.json().get("state") or {}
    except Exception as e:  # noqa: BLE001
        print(f"取真实 state 失败（{e}），用最小骨架", file=sys.stderr)
        return {"ui": "preview", "ver": "preview", "phase": "running", "nodes": [],
                "groups": [], "sub": {}, "ai": {}, "ports": {}}


def fake_accounts() -> dict:
    """两个档案：一个锁好了带池，一个还没锁 —— 覆盖卡片的两种形态。"""
    return {
        "view": "simple",
        "sticky": True,
        "building": False,
        "progress": {"done": 12, "total": 55, "node": "🇸🇬新加坡3", "stage": "测出口"},
        "exitmap": {"exists": True, "built_at": 1764300000, "age_s": 3600,
                    "stale": False, "exits": 12, "nodes_ok": 55, "failed": 0},
        "profiles": [
            {"id": "claude-main", "name": "Claude 主号", "service": "anthropic",
             "service_label": "Anthropic / Claude", "bind_group": "AI-claude-main",
             "locked": True, "locked_ip": "203.0.113.7", "pool_size": 3,
             "bind_node": "🇸🇬新加坡3 | 高速专线-hy2", "drift_30d": 2,
             "probe": {"anthropic": "ok"}, "probe_worst": "ok", "probe_ready": True},
            {"id": "gpt-plus", "name": "GPT Plus", "service": "openai",
             "service_label": "OpenAI / ChatGPT", "bind_group": "AI-gpt-plus",
             "locked": False, "locked_ip": "", "pool_size": 0,
             "bind_node": "", "drift_30d": 0,
             "probe": {"openai": "challenge"}, "probe_worst": "challenge",
             "probe_ready": False},
        ],
    }


STATE: dict = {}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT / "assets"), **kw)

    def log_message(self, *a):        # 静音：预览不需要访问日志
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            body = (ROOT / "assets" / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/state":
            self._json({"ok": True, "state": STATE})
            return
        if path.startswith("/api/"):
            self._json({"ok": True})
            return
        return super().do_GET()

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except Exception:  # noqa: BLE001
            body = {}
        # 让「简单/专业」这类真会被持久化的开关在预览里也生效
        acc = STATE.get("ai_accounts") or {}
        if self.path.split("?")[0] == "/api/ai_view" and body.get("view") in ("simple", "pro"):
            acc["view"] = body["view"]
        if self.path.split("?")[0] == "/api/ai_sticky":
            acc["sticky"] = bool(body.get("on"))
        # 写操作一律回「成功 + 当前 ai 视图」，够前端走完渲染分支
        self._json({"ok": True, "ai": STATE.get("ai_accounts"),
                    "consist": {"service": "anthropic", "loc": "SG", "score": 74,
                                "ok": False, "blocked": ["tz"],
                                "items": [
                                    {"key": "tz", "level": "warn", "title": "系统时区与出口国差 11 小时",
                                     "msg": "出口 SG（UTC+8），系统 UTC-3", "action": "align_tz",
                                     "fix": "对齐到出口国时区，随时可还原"},
                                    {"key": "base_url", "level": "info", "title": "上游是官方域名"},
                                ]}})


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18792
    STATE.update(real_state())
    STATE["ai_accounts"] = fake_accounts()
    print(f"mock 面板： http://127.0.0.1:{port}/  （state 字段 {len(STATE)} 个）")
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
