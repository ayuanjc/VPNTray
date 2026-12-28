"""单实例：互斥体判活 + 进程探测。

run.pyw 不是包内模块（它是 PyInstaller 的入口脚本），用 importlib 按路径加载。
"""
import importlib.util
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _load_run():
    spec = importlib.util.spec_from_file_location("run_entry", ROOT / "run.pyw")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Probe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_mod = _load_run()

    def test_other_instances_excludes_self(self):
        if sys.platform != "win32":
            self.skipTest("进程枚举只在 Windows")
        pids = self.run_mod._other_instances()
        self.assertNotIn(os.getpid(), pids)

    def test_mutex_blocks_second(self):
        if sys.platform != "win32":
            self.skipTest("互斥体只在 Windows")
        name = "Local\\VPNTray-test-runpyw"
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        k32.CreateMutexW.restype = wintypes.HANDLE
        h1 = k32.CreateMutexW(None, False, name)
        e1 = ctypes.get_last_error()
        h2 = k32.CreateMutexW(None, False, name)
        e2 = ctypes.get_last_error()
        self.assertEqual(e1, 0)
        self.assertEqual(e2, 183)   # ERROR_ALREADY_EXISTS
        k32.CloseHandle(h1)
        k32.CloseHandle(h2)

    def test_file_lock_blocks_second_process(self):
        """独占文件锁：父进程持锁时，第二个进程必须拿到 already=True。"""
        if sys.platform != "win32":
            self.skipTest("文件锁只在 Windows 用 msvcrt")
        import subprocess
        import textwrap

        code = textwrap.dedent('''
            import importlib.util, json, sys, time
            spec = importlib.util.spec_from_file_location("run_entry", sys.argv[1])
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            print(json.dumps({"already": m._already_running()}), flush=True)
            time.sleep(10)
        ''')
        run_pyw = str(ROOT / "run.pyw")
        p1 = subprocess.Popen([sys.executable, "-c", code, run_pyw],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            first = p1.stdout.readline()
            p2 = subprocess.run([sys.executable, "-c", code, run_pyw],
                                capture_output=True, timeout=30)
            self.assertIn(b'"already": false', first)
            self.assertIn(b'"already": true', p2.stdout)
        finally:
            p1.kill()
            p1.wait(timeout=10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
