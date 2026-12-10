# -*- coding: utf-8 -*-
"""日志噪声回归（1.4.2）。

用户导出的 app.log 里九成是这三处刷屏：DNS 兜底每 60 秒重启一次、OCR 桥每
31 秒报同一句「找不到 server.mjs」、AI 通道每 60 秒报两条且永远停在「连续
1/2 次」。真正的故障证据（节点 i/o timeout、校园网 204 不通）被淹在里面。
"""
import logging
import types

from vpntray import dnsguard, ocrbridge
from vpntray.app import App


class _Cap(logging.Handler):
    def __init__(self):
        super().__init__()
        self.rows = []

    def emit(self, record):
        self.rows.append((record.levelno, record.getMessage()))


def _capture(name):
    h = _Cap()
    lg = logging.getLogger(name)
    lg.addHandler(h)
    lg.setLevel(logging.DEBUG)
    return h, lg


def _warns(h):
    return [m for lv, m in h.rows if lv >= logging.WARNING]


def test_next_delay_backs_off_and_caps():
    assert dnsguard._next_delay(20, 0) == 20
    assert dnsguard._next_delay(20, 1) == 40
    assert dnsguard._next_delay(20, 2) == 80
    assert dnsguard._next_delay(20, 5) == 600      # 20*32=640，封顶 600
    assert dnsguard._next_delay(20, 99) == 600
    assert dnsguard._next_delay(None, 1) == 40     # 坏 interval 退回 20 起步
    assert dnsguard._next_delay(0, 0) == 1.0       # 0 抬到 1 秒下限


def test_warn_once_throttles_same_reason():
    ocrbridge._warn_at.clear()
    h, lg = _capture("ocrbridge")
    try:
        ocrbridge._warn_once("找不到 server.mjs：E:/x")
        ocrbridge._warn_once("找不到 server.mjs：E:/x")
        ocrbridge._warn_once("PATH 里没有 node")
    finally:
        lg.removeHandler(h)
    ws = _warns(h)
    assert len(ws) == 2, ws
    assert "server.mjs" in ws[0] and "node" in ws[1]


class _FakeAI:
    """_tick_ai 的最小替身：只看失败节流与自愈冷却。"""

    def __init__(self, ok=False, why="api.openai.com 出口地区不受支持"):
        self.settings = {"ai_enabled": True}
        self.kernel = types.SimpleNamespace(running=lambda: True)
        self.ok, self.why = ok, why
        self.healed = 0

    def _work_try(self):
        return True

    def _work_done(self):
        pass

    def _probe_ai(self, timeout=8.0):
        return self.ok, self.why

    def _heal_ai(self):
        self.healed += 1


def test_tick_ai_throttles_but_keeps_count():
    app = _FakeAI()
    h, lg = _capture("app")
    try:
        for _ in range(6):
            App._tick_ai(app, 3)
    finally:
        lg.removeHandler(h)
    ws = _warns(h)
    assert len(ws) == 2, ws            # 连续 1、2 次各一条，之后进 debug
    assert "连续 6 次" not in " ".join(ws)
    assert app._ai_fail == 6            # 计数不再被自愈清零
    assert app.healed == 1              # 10 分钟冷却内只自愈一次


def test_tick_ai_heal_cooldown_expires():
    app = _FakeAI()
    App._tick_ai(app, 3)
    App._tick_ai(app, 3)
    assert app.healed == 1
    app._ai_heal_at = 0.0               # 假装过了 10 分钟
    App._tick_ai(app, 3)
    assert app.healed == 2


def test_tick_ai_resets_on_success():
    app = _FakeAI()
    App._tick_ai(app, 3)
    App._tick_ai(app, 3)
    assert app._ai_fail == 2
    app.ok = True
    App._tick_ai(app, 3)
    assert app._ai_fail == 0
    assert app._ai_heal_at == 0.0
    assert app._ai_heal_said is False
