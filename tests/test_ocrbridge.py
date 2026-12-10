"""OCR 桥守护的单元测试。

三件事必须守住，别的都能商量：
1. 端口上的进程不是 node 时**不许**杀（用户自己起的服务不能被我干掉）；
2. restart = kill + start，顺序错了会在旧进程还活着时「重启」出第二个 node；
3. status() 在桥不是本进程拉起的时候也要能报出目录和 pid（面板要显示）。
"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vpntray import ocrbridge  # noqa: E402


NETSTAT = """
活动连接

  协议  本地地址          外部地址        状态           PID
  TCP    127.0.0.1:7891         0.0.0.0:0              LISTENING       28472
  TCP    127.0.0.1:8791         0.0.0.0:0              LISTENING       28232
  TCP    127.0.0.1:8791         127.0.0.1:52000        ESTABLISHED     28232
"""


class _CP:
    def __init__(self, out="", err="", code=0):
        self.stdout = out.encode("gbk") if isinstance(out, str) else out
        self.stderr = err.encode("gbk") if isinstance(err, str) else err
        self.returncode = code


class PortLookup(unittest.TestCase):
    def test_finds_listening_pid(self):
        with mock.patch.object(ocrbridge.subprocess, "run", return_value=_CP(NETSTAT)):
            self.assertEqual(ocrbridge._pid_on_port(8791), 28232)

    def test_ignores_established_and_other_ports(self):
        with mock.patch.object(ocrbridge.subprocess, "run", return_value=_CP(NETSTAT)):
            self.assertEqual(ocrbridge._pid_on_port(9999), 0)

    def test_netstat_failure_returns_zero(self):
        with mock.patch.object(ocrbridge.subprocess, "run", side_effect=OSError("no netstat")):
            self.assertEqual(ocrbridge._pid_on_port(8791), 0)

    def test_image_of_parses_tasklist_csv(self):
        with mock.patch.object(ocrbridge.subprocess, "run", return_value=_CP('"node.exe","28232","Console","1","120,000 K"\n')):
            self.assertEqual(ocrbridge._image_of(28232), "node.exe")

    def test_image_of_handles_no_match(self):
        with mock.patch.object(ocrbridge.subprocess, "run", return_value=_CP("信息: 没有运行的任务匹配指定标准。\n")):
            self.assertEqual(ocrbridge._image_of(424242), "")


class KillSafety(unittest.TestCase):
    def test_no_listener(self):
        with mock.patch.object(ocrbridge, "_pid_on_port", return_value=0):
            ok, msg = ocrbridge.kill(8791)
        self.assertFalse(ok)
        self.assertIn("没有监听进程", msg)

    def test_refuses_foreign_process(self):
        with mock.patch.object(ocrbridge, "_pid_on_port", return_value=4321), \
             mock.patch.object(ocrbridge, "_image_of", return_value="python.exe"), \
             mock.patch.object(ocrbridge.subprocess, "run") as run:
            ok, msg = ocrbridge.kill(8791)
        self.assertFalse(ok)
        self.assertIn("python.exe", msg)
        run.assert_not_called()

    def test_kills_own_port_refused(self):
        with mock.patch.object(ocrbridge, "_pid_on_port", return_value=os.getpid()):
            ok, msg = ocrbridge.kill(8791)
        self.assertFalse(ok)
        self.assertIn("自己", msg)

    def test_kills_node(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append(argv)
            return _CP("SUCCESS: 已终止进程")

        with mock.patch.object(ocrbridge, "_pid_on_port", return_value=28232), \
             mock.patch.object(ocrbridge, "_image_of", return_value="node.exe"), \
             mock.patch.object(ocrbridge.subprocess, "run", side_effect=fake_run):
            ok, msg = ocrbridge.kill(8791)
        self.assertTrue(ok, msg)
        self.assertEqual(calls[0][:3], ["taskkill", "/PID", "28232"])

    def test_taskkill_failure_reported(self):
        with mock.patch.object(ocrbridge, "_pid_on_port", return_value=28232), \
             mock.patch.object(ocrbridge, "_image_of", return_value="node.exe"), \
             mock.patch.object(ocrbridge.subprocess, "run", return_value=_CP("", "拒绝访问", 1)):
            ok, msg = ocrbridge.kill(8791)
        self.assertFalse(ok)
        self.assertIn("拒绝访问", msg)


class Restart(unittest.TestCase):
    def test_kill_then_start(self):
        order = []
        with mock.patch.object(ocrbridge, "kill", side_effect=lambda port=None: (order.append("kill"), (True, "已结束 pid 1"))[1]), \
             mock.patch.object(ocrbridge, "start", side_effect=lambda **kw: (order.append("start"), (True, "已就绪"))[1]), \
             mock.patch.object(ocrbridge.time, "sleep", return_value=None):
            ok, msg = ocrbridge.restart(port=8791)
        self.assertTrue(ok)
        self.assertEqual(order, ["kill", "start"])
        self.assertIn("已重启", msg)

    def test_start_only_when_nothing_to_kill(self):
        with mock.patch.object(ocrbridge, "kill", return_value=(False, "端口 8791 上没有监听进程")), \
             mock.patch.object(ocrbridge, "start", return_value=(True, "已就绪")):
            ok, msg = ocrbridge.restart(port=8791)
        self.assertTrue(ok)
        self.assertEqual(msg, "已拉起")


class StatusShape(unittest.TestCase):
    def test_reports_dir_and_pid_when_alive(self):
        ocrbridge._state.update({"port": 8791, "dir": "", "started": 0})
        with mock.patch.object(ocrbridge, "health", return_value=(True, "qwen3.5-ocr")), \
             mock.patch.object(ocrbridge, "_resolve_dir", return_value=Path(r"E:\x\ocr-router")), \
             mock.patch.object(ocrbridge, "_pid_on_port", return_value=28232):
            st = ocrbridge.status()
        self.assertTrue(st["ok"])
        self.assertEqual(st["reason"], "qwen3.5-ocr")
        self.assertEqual(st["pid"], 28232)
        self.assertIn("ocr-router", st["dir"])

    def test_dead_bridge_keeps_reason(self):
        ocrbridge._state.update({"port": 8791, "dir": "", "started": 0})
        with mock.patch.object(ocrbridge, "health", return_value=(False, "URLError: refused")):
            st = ocrbridge.status()
        self.assertFalse(st["ok"])
        self.assertIn("refused", st["reason"])


class WebuiRoutes(unittest.TestCase):
    def test_ocr_endpoints_registered(self):
        from vpntray import webui

        class _App:
            settings = {"ocr_bridge": True, "ocr_bridge_port": 8791, "ocr_bridge_dir": ""}

            def __getattr__(self, name):  # 路由表构建只用到 settings，别的一律给个空壳
                return lambda *a, **kw: {"ok": True}

        table = webui.WebUI(_App(), on_quit=None)._table()
        for path in ("/api/ocr/status", "/api/ocr/restart", "/api/ocr/config"):
            self.assertIn(path, table)


class ChildEnvTest(unittest.TestCase):
    """OCR 桥拉 node 时必须摘掉代理变量（1.2.10）：否则 Node 24 的 fetch 会把
    国内上游送去国外节点，TLS 在握手阶段被断，DSH 侧看到 502 ocr_bridge_upstream。"""

    def test_proxy_vars_removed(self):
        env = ocrbridge.child_env({"HTTPS_PROXY": "http://127.0.0.1:7891",
                                   "NODE_USE_ENV_PROXY": "1", "PATH": "C:/x"})
        self.assertNotIn("HTTPS_PROXY", env)
        self.assertNotIn("NODE_USE_ENV_PROXY", env)
        self.assertEqual(env["PATH"], "C:/x")

    def test_no_proxy_keeps_old_and_adds_upstream(self):
        env = ocrbridge.child_env({"NO_PROXY": "localhost,127.0.0.1"})
        parts = env["NO_PROXY"].split(",")
        self.assertIn("localhost", parts)
        self.assertIn("aliyuncs.com", parts)
        self.assertIn("dashscope.aliyuncs.com", parts)

    def test_spawn_env_falls_back_to_none_on_failure(self):
        with mock.patch.object(ocrbridge, "child_env", return_value={}):
            self.assertIsNone(ocrbridge._spawn_env())

class InstalledTest(unittest.TestCase):
    """1.4.3：没装 ocr-router 的电脑不起守护、面板显示「未安装」，判据就是 installed()。"""

    def test_true_when_server_mjs_present(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            Path(d, "server.mjs").write_text("// x", encoding="utf-8")
            self.assertTrue(ocrbridge.installed(d))

    def test_false_when_no_candidate_has_server_mjs(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(ocrbridge, "_resolve_dir", return_value=Path(d)):
                self.assertFalse(ocrbridge.installed(None))


if __name__ == "__main__":
    unittest.main(verbosity=2)


class StartSpawnPath(unittest.TestCase):
    """1.3.0 起 child_env / _spawn_env 被插进 start() 中间，拉起 node 的那段变成
    _spawn_env 里 return 之后的死代码：桥没在跑时 start() 返回 None，app 启动时
    「_ob_ok, _ob_why = ensure(...)」直接抛 cannot unpack，守护线程从没起来过。
    以前的测试都把 start 整个 mock 掉了，所以一直没发现。这里走真实的 start()。"""

    def setUp(self) -> None:
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "server.mjs").write_text("// stub", encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, health_seq):
        calls = iter(health_seq)
        proc = mock.Mock(pid=4242)
        with mock.patch.object(ocrbridge, "health", side_effect=lambda port=None: next(calls)), \
             mock.patch.object(ocrbridge.shutil, "which", return_value=r"C:\node\node.exe"), \
             mock.patch.object(ocrbridge.subprocess, "Popen", return_value=proc) as popen, \
             mock.patch.object(ocrbridge.time, "sleep", return_value=None):
            res = ocrbridge.start(dir=str(self.d), port=8791)
        return res, popen

    def test_spawns_node_when_not_running(self):
        res, popen = self._run([(False, "refused"), (True, "qwen-ocr")])
        self.assertEqual(res, (True, "qwen-ocr"))
        popen.assert_called_once()
        args, kw = popen.call_args
        self.assertEqual(args[0][1], str(self.d / "server.mjs"))
        self.assertEqual(kw["cwd"], str(self.d))
        # 拉起时摘掉代理变量（上游是国内 API，走 7891 会在 TLS 握手被断）
        self.assertNotIn("HTTPS_PROXY", kw["env"] or {})

    def test_returns_tuple_when_never_ready(self):
        with mock.patch.object(ocrbridge, "START_WAIT", 0.0):
            res, popen = self._run([(False, "refused")] + [(False, "timed out")] * 50)
        popen.assert_called_once()
        self.assertIsInstance(res, tuple)
        self.assertFalse(res[0])
        self.assertIn("未就绪", res[1])

    def test_ensure_always_unpackable(self):
        # app.py 写的是 `_ob_ok, _ob_why = ocrbridge.ensure(...)`
        with mock.patch.object(ocrbridge, "health", return_value=(False, "refused")), \
             mock.patch.object(ocrbridge.shutil, "which", return_value=None):
            ok, why = ocrbridge.ensure(dir=str(self.d), port=8791)
        self.assertFalse(ok)
        self.assertIn("node", why)
