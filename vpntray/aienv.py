"""AI 编程工具的环境变量与链路（1.3.0）。

为什么需要这一层：Claude Code / Codex / Gemini CLI 都是命令行程序，它们不读
Windows 的系统代理（WinINET 设置），只认 HTTP_PROXY / HTTPS_PROXY 这类环境
变量。模块分流只解决"内核把包送去哪"，管不到"程序有没有把包发给内核"：
tun 关着、程序又没设代理时，这些 CLI 的流量是直连出去的，走哪个节点都与它无关。

所以这里的职责只有两件：
  1) 认出来机器上有哪些 CLI（只查 PATH，不启动它们）；
  2) 帮用户把 HTTPS_PROXY 指到本机 mixed 端口，并且能一键还原原值。

边界：只写 HKCU 的 Environment 键（当前用户，不需要管理员），只写这一次改动涉及的三类键，
改动前把原值备份到 data/aienv-backup.json；不碰系统级环境变量，不碰 netsh，不写 PATH。
"""
from __future__ import annotations

import ctypes
import json
import logging
import pathlib
import shutil
import socket
import ssl
import time
import winreg
from typing import Any, Iterable
from urllib.parse import urlsplit

from . import paths

log = logging.getLogger("aienv")

ENV_KEY = r"Environment"
PROXY_KEYS = ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy")
# 有些工具也认 ALL_PROXY；清理时一起看，但只清指向本机端口的，不动用户自己的代理
ALL_PROXY_KEYS = ("ALL_PROXY", "all_proxy")
SCAN_KEYS = PROXY_KEYS + ALL_PROXY_KEYS
NO_PROXY_KEY = "NO_PROXY"
BACKUP_NAME = "aienv-backup.json"

# 认得出、也值得认的四个 CLI：key, 显示名, 可执行名候选, 探测用主机
TOOLS = (
    ("claude", "Claude Code", ("claude.cmd", "claude.exe", "claude"), "api.anthropic.com"),
    ("codex", "Codex CLI", ("codex.cmd", "codex.exe", "codex"), "api.openai.com"),
    ("gemini", "Gemini CLI", ("gemini.cmd", "gemini.exe", "gemini"),
     "generativelanguage.googleapis.com"),
    ("antigravity", "Antigravity", ("antigravity.exe", "antigravity"), "antigravity.google"),
    # ccr = Claude Code Router：给 Claude Code 换上游的中转站，用户装了它就一定在用它
    ("ccr", "Claude Code Router", ("ccr.cmd", "ccr.exe", "ccr"), "api.anthropic.com"),
)

NO_PROXY_ADD = ("localhost", "127.0.0.1", "::1", "*.local", ".local")
# 探测超时：CONNECT 与 TLS 分开。mihomo 在 global 模式下要出国绕一圈，
# 5 秒给不够 —— 实测 generativelanguage.googleapis.com 在 5 秒时刚好卡在握手。
CONNECT_TIMEOUT = 8.0
TLS_TIMEOUT = 12.0
PROBE_TIMEOUT = CONNECT_TIMEOUT


def _backup_path() -> pathlib.Path:
    return pathlib.Path(paths.DATA) / BACKUP_NAME


def _read_env(keys: Iterable[str] | None = None) -> dict[str, str]:
    """读 HKCU 的 Environment 键 里我们关心的键（读不到就是没设）。"""
    names = PROXY_KEYS + (NO_PROXY_KEY,) if keys is None else tuple(keys)
    out: dict[str, str] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ENV_KEY) as k:
            for name in names:
                try:
                    v, _ = winreg.QueryValueEx(k, name)
                    out[name] = str(v)
                except FileNotFoundError:
                    continue
    except OSError:
        pass
    return out


def _write_env(values: dict[str, str]) -> str:
    """写 HKCU 的 Environment 键，并广播 WM_SETTINGCHANGE。返回空串表示成功。

    注意：广播只让新开的进程看到新值，已经在跑的终端要重开 —— 这条写进界面提示，
    不然用户会以为"点了按钮没生效"。
    """
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ENV_KEY, 0, winreg.KEY_SET_VALUE) as k:
            for name, val in values.items():
                if val == "":
                    try:
                        winreg.DeleteValue(k, name)
                    except FileNotFoundError:
                        pass
                else:
                    winreg.SetValueEx(k, name, 0, winreg.REG_SZ, val)
    except OSError as e:
        return "写环境变量失败：%s" % e
    try:
        # HWND_BROADCAST=0xFFFF, WM_SETTINGCHANGE=0x1A, SMTO_ABORTIFHUNG=2
        ctypes.windll.user32.SendMessageTimeoutW(
            ctypes.c_void_p(0xFFFF), 0x1A, 0, ctypes.c_wchar_p("Environment"), 2, 3000, None)
    except Exception:  # noqa: BLE001
        pass
    return ""


def _proxy_url(port: int) -> str:
    return "http://127.0.0.1:%d" % int(port)


def _merge_no_proxy(old: str) -> str:
    parts = [x.strip() for x in (old or "").split(",") if x.strip()]
    low = {x.lower() for x in parts}
    for want in NO_PROXY_ADD:
        if want.lower() not in low:
            parts.append(want)
            low.add(want.lower())
    return ",".join(parts)


def _is_our_proxy(value: Any, port: int | None = None) -> bool:
    """判断环境变量值是不是指向本机代理端口（127.0.0.1 / localhost / ::1）。"""
    v = str(value or "").strip()
    if not v:
        return False
    if "://" not in v:
        v = "http://" + v
    try:
        u = urlsplit(v)
        host = (u.hostname or "").lower()
        got = u.port
    except ValueError:
        return False
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False
    if port is None:
        return True
    try:
        return int(got) == int(port)
    except (TypeError, ValueError):
        return False


def _cleanup_loopback(port: int | None) -> tuple[list[str], str]:
    """删掉指向本机代理端口的变量；返回 (被删的键, 错误)。"""
    cur = _read_env(SCAN_KEYS)
    values = {name: "" for name in SCAN_KEYS if _is_our_proxy(cur.get(name), port)}
    if not values:
        return [], ""
    err = _write_env(values)
    return ([] if err else sorted(values)), err


def _tls_ok(sock: socket.socket, host: str, timeout: float = TLS_TIMEOUT) -> tuple[bool, str]:
    try:
        sock.settimeout(timeout)
        ctx = ssl.create_default_context()
        with ctx.wrap_socket(sock, server_hostname=host) as ss:
            return True, ""
    except Exception as e:  # noqa: BLE001
        return False, "%s: %s" % (type(e).__name__, e)


def _via_proxy(host: str, port: int, proxy_port: int, timeout: float = PROBE_TIMEOUT) -> dict[str, Any]:
    """用 CONNECT 隧道验证"经本机 mixed 端口能否与目标完成 TLS 握手"。"""
    t0 = time.time()
    sock = None
    try:
        sock = socket.create_connection(("127.0.0.1", int(proxy_port)), timeout=timeout)
        sock.settimeout(timeout)
        req = "CONNECT %s:443 HTTP/1.1\r\nHost: %s:443\r\n\r\n" % (host, host)
        sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 4096:
            chunk = sock.recv(512)
            if not chunk:
                break
            buf += chunk
        head = buf.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        if " 200" not in head:
            return {"ok": False, "ms": int((time.time() - t0) * 1000),
                    "error": "代理拒绝 CONNECT：%s" % head[:80]}
        ok, err = _tls_ok(sock, host)
        ms = int((time.time() - t0) * 1000)
        return {"ok": ok, "ms": ms, "error": err}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "ms": int((time.time() - t0) * 1000),
                "error": "%s: %s" % (type(e).__name__, e)}
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _direct(host: str, timeout: float = PROBE_TIMEOUT) -> dict[str, Any]:
    t0 = time.time()
    sock = None
    try:
        sock = socket.create_connection((host, 443), timeout=timeout)
        ok, err = _tls_ok(sock, host)
        return {"ok": ok, "ms": int((time.time() - t0) * 1000), "error": err}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "ms": int((time.time() - t0) * 1000),
                "error": "%s: %s" % (type(e).__name__, e)}
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _which(names: tuple[str, ...]) -> str:
    for name in names:
        p = shutil.which(name)
        if p:
            return p
    return ""


def status(mixed_port: int = 7891, probe: bool = False) -> dict[str, Any]:
    """工具清单 + 当前环境变量 + 是否由我们设过（有备份）。probe=True 才联网验证。"""
    env = _read_env()
    tools = []
    for key, title, names, host in TOOLS:
        path = _which(names)
        item: dict[str, Any] = {
            "key": key,
            "title": title,
            "found": bool(path),
            "path": path,
            "host": host,
        }
        if path and probe:
            item["via_proxy"] = _via_proxy(host, 443, mixed_port)
            item["direct"] = _direct(host)
        tools.append(item)
    want = _proxy_url(mixed_port)
    cur = env.get("HTTPS_PROXY") or env.get("https_proxy") or ""
    return {
        "ok": True,
        "tools": tools,
        "env": env,
        "want": want,
        "applied": cur.strip().lower() == want,
        "mixed_port": int(mixed_port),
        "has_backup": _backup_path().exists(),
        "note": "环境变量只对新开的终端生效；已在跑的 Claude Code / Codex 要重启。退出或断开 VPNTray 时会自动还原。",
    }


def apply(mixed_port: int = 7891) -> dict[str, Any]:
    """把代理指到本机 mixed 端口。第一次调用会把原值备份下来。"""
    port = int(mixed_port)
    url = _proxy_url(port)
    old = _read_env()
    bak = _backup_path()
    if not bak.exists():
        try:
            bak.parent.mkdir(parents=True, exist_ok=True)
            bak.write_text(json.dumps({"env": old, "port": port}, ensure_ascii=False, indent=1),
                           encoding="utf-8")
        except OSError as e:
            return {"ok": False, "error": "备份原环境变量失败，为安全起见不做改动：%s" % e}
    values = {
        "HTTPS_PROXY": url,
        "HTTP_PROXY": url,
        "https_proxy": url,
        "http_proxy": url,
        NO_PROXY_KEY: _merge_no_proxy(old.get(NO_PROXY_KEY, "")),
    }
    err = _write_env(values)
    if err:
        return {"ok": False, "error": err}
    return {"ok": True, "applied": True, "env": values,
            "note": "已指向 %s。新开终端生效；已开的窗口要重开。退出或断开 VPNTray 时会自动还原。" % url}


def clear(mixed_port: int | None = None) -> dict[str, Any]:
    """还原到备份里的原值；没有备份就只删指向本机代理端口的键。

    mixed_port 用来限定范围：只清指向 VPNTray mixed 端口的 HTTP(S)_PROXY / ALL_PROXY，
    不碰用户自己的 7897 之类本地代理。退出或断开时必须调用 —— 否则 7891 一停，
    读环境变量的 Node / Python / git / Codex 会一直连死端口。
    """
    bak = _backup_path()
    port = int(mixed_port) if mixed_port else None
    if bak.exists():
        try:
            data = json.loads(bak.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            removed, err = _cleanup_loopback(port)
            if err:
                return {"ok": False, "error": err}
            return {"ok": True, "applied": False, "removed": removed, "changed": bool(removed),
                    "note": "备份读取失败，已按本机端口清理环境变量：%s" % e}
        old = data.get("env") if isinstance(data, dict) else None
        if not isinstance(old, dict):
            removed, err = _cleanup_loopback(port)
            if err:
                return {"ok": False, "error": err}
            return {"ok": True, "applied": False, "removed": removed, "changed": bool(removed),
                    "note": "备份内容不认识，已按本机端口清理环境变量"}
        if port is None and isinstance(data, dict) and data.get("port"):
            try:
                port = int(data.get("port"))
            except (TypeError, ValueError):
                port = None
        values: dict[str, str] = {}
        # Windows 的环境变量名**不区分大小写**：HTTPS_PROXY 与 https_proxy 落在同一个
        # 注册表值上。备份里通常只有大写那份，若照 PROXY_KEYS 的四个写法逐个写回，
        # 小写那份会算出 ""，DeleteValue 就把刚还原好的大写值一起删掉 ——
        # 用户原本指向公司代理的 HTTPS_PROXY 会这样永久丢失。
        # 因此这里只按规范名（大写）写一次，小写变体由系统共享同一个值。
        for name in ("HTTPS_PROXY", "HTTP_PROXY", NO_PROXY_KEY):
            val = str(old.get(name) or old.get(name.lower()) or "")
            # 旧版本可能把指向死端口的脏值当原值备份；退出时绝不能原样装回去
            if name in PROXY_KEYS and _is_our_proxy(val, port):
                val = ""
            values[name] = val
        current = _read_env(SCAN_KEYS)
        for name in ALL_PROXY_KEYS:
            if _is_our_proxy(current.get(name), port):
                values[name] = ""
        err = _write_env(values)
        if err:
            return {"ok": False, "error": err}
        try:
            bak.unlink()
        except OSError:
            pass
        removed = sorted(k for k, v in values.items() if v == "")
        return {"ok": True, "applied": False, "restored": values, "removed": removed,
                "changed": True, "note": "已还原成原来的环境变量（没有的键已删除）。"}
    removed, err = _cleanup_loopback(port)
    if err:
        return {"ok": False, "error": err}
    if not removed:
        return {"ok": True, "applied": False, "removed": [], "changed": False,
                "note": "没有本软件设过的代理变量，未做改动。"}
    return {"ok": True, "applied": False, "removed": removed, "changed": True,
            "note": "已删掉指向本机代理的环境变量。"}


def cleanup_on_exit(mixed_port: int = 7891) -> dict[str, Any]:
    """退出 / 断开 / 停内核时调用：还原代理环境变量，防止指向已关闭的端口。"""
    res = clear(mixed_port=mixed_port)
    if res.get("ok") and res.get("changed"):
        log.info("环境变量清理：%s", res.get("note") or "")
    elif not res.get("ok"):
        log.warning("环境变量清理失败：%s", res.get("error"))
    return res

