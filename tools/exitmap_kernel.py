"""起一个独立的 mihomo 实例做出口画像，全程不碰正在用的那个。

为什么需要它：出口画像要遍历几十个节点，而主实例上同时跑着 App 的健康验证、
测速、订阅刷新 —— 两套流程抢同一个 selector，测出来的全是半切换窗口的噪声
（实测 55/55 假失败，日志里只有 SSLEOF / 10053）。画像必须独占一个内核。

这里复制当前 config.yaml，改端口、关 tun、换 secret、独立数据目录，
画像结束直接 kill。主通道（7891/9091）零影响。

用法：
    python tools/exitmap_kernel.py start
    python tools/exitmap_kernel.py status
    python tools/exitmap_kernel.py stop
"""

import json
import os
import re
import shutil
import subprocess
import sys

MIXED_PORT = 17891
CTL_PORT = 19091
SECRET = "exitmap"

SRC_DATA = os.environ.get("VPNTRAY_DATA", "E:/VPNTray-2.5.7/data")
MIHOMO = os.environ.get("MIHOMO_EXE", "E:/VPNTray-2.5.7/bin/mihomo.exe")
WORK = os.path.join(os.environ.get("TEMP") or "/tmp", "exitmap-kernel")
PIDFILE = os.path.join(WORK, "pid.json")

DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def _ctl():
    import requests
    s = requests.Session()
    s.trust_env = False
    return s, "http://127.0.0.1:%d" % CTL_PORT, {"Authorization": "Bearer " + SECRET}


def prepare():
    os.makedirs(WORK, exist_ok=True)
    for name in ("GeoIP.dat", "GeoSite.dat"):
        src = os.path.join(SRC_DATA, name)
        dst = os.path.join(WORK, name)
        if os.path.exists(src):
            if not os.path.exists(dst) or os.path.getsize(dst) != os.path.getsize(src):
                shutil.copy2(src, dst)
    src_cfg = os.path.join(SRC_DATA, "config.yaml")
    text = open(src_cfg, encoding="utf-8").read()
    text = re.sub(r"(?m)^mixed-port:.*$", "mixed-port: %d" % MIXED_PORT, text)
    text = re.sub(r"(?m)^port:.*$", "port: 0", text)
    text = re.sub(r"(?m)^socks-port:.*$", "socks-port: 0", text)
    text = re.sub(r"(?m)^external-controller:.*$",
                  "external-controller: 127.0.0.1:%d" % CTL_PORT, text)
    text = re.sub(r"(?m)^secret:.*$", "secret: " + SECRET, text)
    text = re.sub(r"(?m)^log-level:.*$", "log-level: warning", text)
    # listeners 是用户手写给 Claude / Codex / Gemini 的固定端口出口
    # （7893 / 7900 / 7901）。画像实例再绑一遍会和主实例抢端口，而且画像
    # 需要自由切节点，绑死某个节点没有意义 —— 整段去掉。
    # 注意不能写成 ^listeners:\s*\n —— \s 会吃掉换行，后面的缩进行就匹配不上了，
    # 结果是 key 被删、条目留在原地，yaml 变成「- name: ... 挂在 geo-auto-update 下」
    # 这种半截状态，内核报 "did not find expected key"。
    text = re.sub(r"(?ms)^listeners:.*\Z", "", text).rstrip() + "\n"
    # tun 会抢全局路由，两个实例同时开就互相切断
    m = re.search(r"(?ms)^tun:.*?(?=^[A-Za-z][A-Za-z0-9_-]*:)", text)
    if m:
        block = re.sub(r"(?m)^(\s+enable:\s*)\S+", r"\1false", m.group(0))
        text = text.replace(m.group(0), block)
    dst_cfg = os.path.join(WORK, "config.yaml")
    with open(dst_cfg, "w", encoding="utf-8") as f:
        f.write(text)
    return dst_cfg


def running_pid():
    try:
        info = json.load(open(PIDFILE, encoding="utf-8"))
    except Exception:
        return None
    pid = info.get("pid")
    if not pid:
        return None
    try:
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                             capture_output=True, text=True, timeout=10).stdout
        return pid if "mihomo" in out.lower() else None
    except Exception:
        return None


def start():
    pid = running_pid()
    if pid:
        print("already running pid=%d" % pid)
        return 0
    cfg = prepare()
    # 输出必须落盘：全部丢 DEVNULL 时，配置解析 fatal 也只会看到
    # "not ready after 20s"，根因（哪条规则悬空）一个字都看不到。
    logf = open(os.path.join(WORK, "kernel.log"), "w", encoding="utf-8", errors="replace")
    p = subprocess.Popen([MIHOMO, "-f", cfg, "-d", WORK],
                         stdout=logf, stderr=subprocess.STDOUT,
                         creationflags=DETACHED, close_fds=True)
    json.dump({"pid": p.pid, "mixed": MIXED_PORT, "ctl": CTL_PORT},
              open(PIDFILE, "w", encoding="utf-8"))
    return wait_ready(p.pid)


def _tail_log(lines=12):
    try:
        with open(os.path.join(WORK, "kernel.log"), encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-lines:])
    except OSError:
        return ""


def wait_ready(pid, seconds=20):
    import time
    s, base, hdr = _ctl()
    for _ in range(seconds * 2):
        try:
            r = s.get(base + "/version", headers=hdr, timeout=3)
            if r.status_code == 200:
                n = len(s.get(base + "/proxies", headers=hdr, timeout=8).json().get("proxies", {}))
                print("ready pid=%d mixed=%d ctl=%d proxies=%d" % (pid, MIXED_PORT, CTL_PORT, n))
                return 0
        except Exception:
            pass
        time.sleep(0.5)
    print("not ready after %ds" % seconds)
    tail = _tail_log()
    if tail:
        print("--- kernel.log tail ---")
        print(tail)
    return 1


def status():
    pid = running_pid()
    if not pid:
        print("not running")
        return 1
    s, base, hdr = _ctl()
    try:
        v = s.get(base + "/version", headers=hdr, timeout=4).json()
        n = len(s.get(base + "/proxies", headers=hdr, timeout=8).json().get("proxies", {}))
        print("running pid=%d version=%s proxies=%d mixed=%d" %
              (pid, v.get("version"), n, MIXED_PORT))
        return 0
    except Exception as e:
        print("pid=%d but controller unreachable: %s" % (pid, e))
        return 1


def stop():
    pid = running_pid()
    if not pid:
        print("not running")
        return 0
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=15)
    try:
        os.remove(PIDFILE)
    except OSError:
        pass
    print("stopped pid=%d" % pid)
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    sys.exit({"start": start, "stop": stop, "status": status}.get(cmd, status)())
