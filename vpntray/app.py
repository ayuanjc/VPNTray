"""应用核心：状态机 + 订阅/内核/测速/系统代理的编排。"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

import requests

from . import __version__ as _VERSION
from . import aiaccounts, aiconsist, ai_exitmap, aienv, aisticky, autostart, campus, configgen, disguise, dnsguard, doctor, github_ops, hotspot, kernel as kernel_mod, modules as modules_mod, netguard, ocrbridge, purity, subscription, sysproxy
from .api import ApiError, MihomoAPI
from .kernel import Kernel
from .paths import BIN, CONFIG, DELAYS, LOGS, SUB_CACHE, UI_DIR, ensure_dirs
from .settings import Settings


def _num(v: Any, default: float = 0.0) -> float:
    """把内核回来的数字转成 float。

    bool 不算数字：Python 里 True + 1 == 2，直接用 float() 会把 true 当成 1 算进流量。
    NaN / ±inf 也一并挡掉，否则前端 toFixed 会抛错、排序会退化成随机。
    """
    if isinstance(v, bool):
        return default
    try:
        n = float(v)
    except (TypeError, ValueError):
        return default
    if n != n or n in (float("inf"), float("-inf")):
        return default
    return n

log = logging.getLogger("app")

# 打包成无控制台的 exe 后，任何 subprocess 都会闪一个黑框（git config 这种
# 几百毫秒的命令也会）。统一带上这个标志。
CREATE_NO_WINDOW = 0x08000000


def _version() -> str:
    """当前版本号，和 webui.UI_VER 同源（都来自 vpntray/__init__）。"""
    return _VERSION


def _int(v: Any, default: int = 0, lo: int | None = None, hi: int | None = None) -> int:
    """把 settings/JSON 里的脏值收敛成合法整数，越界回落默认值。"""
    try:
        n = int(v)
    except (TypeError, ValueError):
        return default
    if lo is not None and n < lo:
        return default
    if hi is not None and n > hi:
        return default
    return n


def _match_target(rules: Any) -> str:
    """从配置的 rules 里按内容取 MATCH 的目标组名，取不到返回空串。

    为什么不再写 rules[-1]：顺序不是这份代码能假定的，而越界会让 prepare_config
    整个抛 IndexError，表现为「启动失败：配置失败」。按内容找，找不到由调用方兜底。
    """
    for line in reversed(list(rules or [])):
        s = str(line).strip()
        if not s.upper().startswith("MATCH"):
            continue
        _, _, tail = s.partition(",")
        # MATCH,<组名>：组名后面即便带别的参数也只要第一段
        return tail.split(",", 1)[0].strip()
    return ""


class App:
    def __init__(self) -> None:
        ensure_dirs()
        self.settings = Settings()
        # 场景/规则模块是数据文件：首次运行把内置的 Steam / GitHub 物化到
        # data/modules/，之后用户删改都由文件说了算（不再写回）。
        modules_mod.ensure_builtins(self.settings)
        # 老机器上的内置模块是旧定义物化出来的：1.3.0 收掉了 Google 的
        # googleapis.com 宽域与 DOMAIN-KEYWORD，不刷新那份 json 新规则就不生效。
        # 只刷规则内容，用户的开关与节点选择不动。
        try:
            modules_mod.refresh_builtins()
        except Exception:  # noqa: BLE001
            log.warning("刷新内置模块规则失败（不影响启动）", exc_info=True)
        # 1.3.0：9 个游戏启动器模块合并成一个「游戏加速」。旧 json 保留但停用，
        # 幂等；用户想拆回去改 enabled 即可（merged_into 只是标记）。
        try:
            modules_mod.merge_games()
        except Exception:  # noqa: BLE001
            log.warning("合并游戏模块失败（不影响启动）", exc_info=True)
        # 旧版的 steam_* / github_* 只是模块首次物化时的取值来源：模块文件已经在
        # 磁盘上了，这些键再留着会让「我改了设置怎么不生效」变成常驻疑问。
        try:
            self.settings.migrate()
        except Exception:  # noqa: BLE001
            log.warning("设置迁移失败（不影响启动）", exc_info=True)
        self.api = MihomoAPI(
            port=_int(self.settings.get("controller_port"), 9091, 1024, 65535),
            secret=self.settings.get("secret", ""),
        )
        self.kernel = Kernel(self.api, self.settings)
        # AI 出口守卫：一个账号一个固定出口。它自己管档案与画像，app 只提供
        # 「内核能不能独占」这一个开关 —— 画像遍历节点期间任何人都不许碰 selector。
        self.ai_sticky = aisticky.AiSticky(
            self.settings, self.api,
            port=_int(self.settings.get("mixed_port"), 7891, 1024, 65535),
            acquire=self._work_try, release=self._work_done,
            notify=lambda title, msg: self.notify(f"{title}：{msg}"),
        )

        self.on_change: Callable[[], None] | None = None
        self.on_notify: Callable[[str, str], None] | None = None
        self.on_quit: Callable[[], None] | None = None   # 更新装完后要主动退出

        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

        self.state: dict[str, Any] = {
            "phase": "空闲",
            "kernel_ok": False,
            "dns_running": False,           # 本地 DNS 兜底是否已在 127.0.0.1:53 上服务
            "dns_reason": "",               # 没起来的原因（端口被占等）
            "error": "",
            "mode": self.settings.get("mode", "rule"),
            "main_group": self.settings.get("main_group", "节点选择"),
            "group_now": "",
            "group_all": [],
            "delays": {},                   # {节点名: 毫秒}；只有测速成功才整体替换
            "delay_error": "",              # 最近一次测速失败原因（旧结果继续留着）
            "proxies": {},
            "traffic": {"up": 0, "down": 0, "up_speed": 0, "down_speed": 0},
            "connections": 0,
            "sysproxy": False,
            "autostart": autostart.enabled(),
            "sub_last_ok": 0.0,
            "sub_last_try": 0.0,
            "sub_error": "",
            "sub_nodes": 0,
            "info_nodes": [],
            "purity": purity.load_all(),   # {节点名: 纯净度结果}
            "speed": {},                    # {节点名: 带宽结果}
            "progress": {"kind": "", "done": 0, "total": 0, "text": ""},
            "busy": "",
            "started_at": 0.0,
            "update": {},                   # 最近一次检查更新的结果
            "github": {},                   # 最近一次 GitHub 链路自检结果
            "git_proxy": "",                # git 全局 http.proxy 的当前值
            "git_proxy_note": "",           # 本次启动有没有帮用户纠正过
            "gh_busy": False,               # GitHub 自检在后台跑（前端据此转圈）
            "conflict": {},                 # 最近一次代理冲突扫描结果（net_scan 写入）
            "sysproxy_hold": False,         # 用户手动关过系统代理：别再自动打开
            # 装到 Program Files 后 data 目录可能不可写，paths 会在 import 期退到
            # %LOCALAPPDATA%。界面必须能看见这件事，否则「设置存不上」永远查不出来。
            "data_dir": str(self.settings.get("data_dir") or ""),
            "data_dir_fallback": bool(self.settings.get("data_dir_fallback")),
            "kernel_skip": False,           # 上次重启内核是「抢不到锁跳过」而不是失败
        }
        self.gh = github_ops.GithubOps(self)   # GitHub 自检/git 代理（实现见 github_ops.py）
        self._last_conn = (0, 0, 0.0)  # up, down, ts
        self._delays_ts = 0.0
        self._loops_started = False
        self._health_fail = 0
        self._purity_running = False
        self._speed_running = False
        # 订阅兜底切走时置位：防止 use_subscription → update_subscription 失败
        # 再兜底 → 又切回去的死循环
        self._sub_fallback_busy = False
        self._probe_busy = False
        self._update_busy = False
        self._task_lock = threading.Lock()   # 检测类长任务的互斥
        # 「会动内核」的活儿（重启内核 / 切 TUN / 体检 / 健康探测）共用的总锁。
        # 用 RLock：set_tun() 持锁后还要调 restart_kernel()，同一线程必须能重入；
        # 跨线程一律非阻塞抢，抢不到就跳过本轮，绝不排队。
        self._work_lock = threading.RLock()
        self._power_busy = False             # 总开关防连点
        self._github_busy = False
        self._gh_lock = threading.Lock()    # 自检本身要几十秒，check-then-set 必须原子
        self._shutting = False
        # 上次测出来的延迟直接读回来：重启程序 / 刷新面板不该是一片空白
        self._load_delays()

    def _claim_task(self, flag: str) -> bool:
        """「有没有任务在跑」+「置位」必须原子：面板双击就能并发两份，
        两份会互相抢节点，最终把出口 IP / 速度写到错节点上。"""
        with self._task_lock:
            if self._purity_running or self._speed_running:
                return False
            setattr(self, flag, True)
            return True

    def _work_try(self) -> bool:
        """非阻塞抢「动内核」总锁；抢不到说明别人正在改内核，本轮跳过。

        为什么不用 state["busy"] 当锁：busy 是给面板看的文案，任何任务收尾都会
        把它清空，于是测速进行中另一个线程读到空串就以为没人在跑，两边一起切节点。
        """
        return self._work_lock.acquire(blocking=False)

    def _work_done(self) -> None:
        """释放总锁。已经被外层（同一线程的重入）持有时只减计数，不会真放掉。"""
        try:
            self._work_lock.release()
        except RuntimeError:
            # 未持有时 release 会抛 RuntimeError：说明调用方路径出错，别让它盖住
            # 真正的错误，只记一条。
            log.debug("_work_done 在没有持锁的情况下被调用")

    # ══════════ 对外只读快照 ══════════
    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            s = dict(self.state)
            s["group_all"] = list(self.state["group_all"])
            s["delays"] = dict(self.state["delays"])
            s["traffic"] = dict(self.state["traffic"])
            return s

    def _set(self, **kw: Any) -> None:
        with self._lock:
            self.state.update(kw)
        self._changed()

    def _set_progress(self, kind: str = "", done: int = 0, total: int = 0, text: str = "") -> None:
        """长任务进度（前端进度条用）。不触发 UI 回调，靠轮询带出去。"""
        with self._lock:
            self.state["progress"] = {"kind": kind, "done": done, "total": total, "text": text}

    def _changed(self) -> None:
        cb = self.on_change
        if cb:
            try:
                cb()
            except Exception as e:  # noqa: BLE001
                log.debug("UI 回调异常: %s", e)

    def notify(self, msg: str, title: str = "VPN Tray") -> None:
        if not self.settings.get("notify", True):
            return
        cb = self.on_notify
        if cb:
            try:
                cb(msg, title)
            except Exception:  # noqa: BLE001
                pass

    # ══════════ 启动 / 关闭 ══════════
    def start(self) -> bool:
        # 版本行必须最先落盘：以前日志里没有任何版本号，出了问题只能靠
        # 提示文案去考古（朋友那份 2026-10 的日志就是靠「缺少 WebView2 运行时」
        # 这句才反推出来是 2.0.1 代的 ui_native）。
        log.info("VPNTray %s 启动（frozen=%s，Python %s）",
                 _version(), bool(getattr(sys, "frozen", False)),
                 ".".join(str(x) for x in sys.version_info[:3]))
        # 新版解压到新目录后，注册表里的自启项还指着旧目录的 exe：
        # 不修正的话，下次开机跑的还是旧版本（"我明明更新了却没用"）。
        if self.settings.get("autostart", True):
            try:
                autostart.refresh()
            except Exception:  # noqa: BLE001
                log.warning("自启路径检查失败", exc_info=True)
        # 本地 DNS 兜底：Node/c-ares、Go 的 netgo 解析器这一类程序不走系统缓存
        # 服务（Dnscache），而是自己判断「本机解析器」。Windows 读不到全局
        # NameServer 时它们默认 127.0.0.1:53，本机没人监听就每次解析都
        # ECONNREFUSED/ETIMEDOUT —— 表现为「网页能开，AI 面板和 Node 工具全 502」。
        # 53 已经有别的软件在服务就跳过，绝不抢端口、不改系统 DNS 设置。
        if self.settings.get("dns_guard", True):
            try:
                guard = dnsguard.ensure()
                self._set(dns_running=guard.running, dns_reason=guard.reason)
                if guard.running:
                    log.info("本地 DNS 兜底就绪：127.0.0.1:53（给 Node/c-ares 类程序用）")
                else:
                    log.info("本地 DNS 兜底跳过：%s", guard.reason)
                # 起完不算完：托盘一跑就是几天，中间可能被别的软件抢端口又放开、
                # 自己的收包线程意外退出。交给自检线程每 20 秒看一眼，掉了就拉回来。
                dnsguard.watch(enabled=lambda: bool(self.settings.get("dns_guard", True)))
            except Exception as e:  # noqa: BLE001
                log.warning("本地 DNS 兜底启动失败: %s", e)
        self._set(phase="准备配置", busy="启动中")
        # 一定要在 prepare_config 之前：它负责把 settings 写进 config.yaml，
        # 晚一步内核就已经按 tun.enable=true 起过了
        self._drop_tun_without_admin()
        ok = self.prepare_config(initial=True)
        if not ok:
            # 「还没填订阅」是首次使用的正常起点，不是故障：
            # 报成「配置失败」会让新用户以为装坏了，界面也只能看到一条红色报错。
            err = str(self.state.get("error") or "")
            if not err or "未配置订阅" in err or "订阅缓存不可用" in err:
                self._set(phase="待添加订阅", error="", busy="")
                log.info("尚未配置订阅，等待用户添加")
            else:
                self._set(phase="配置失败", busy="")
            return False

        self._set(phase="启动内核", busy="启动中")
        if not self.kernel.start():
            self._set(phase="内核启动失败", error=self.kernel.last_error, busy="")
            self.notify(self.kernel.last_error)
            return False

        self._set(kernel_ok=True, error="", started_at=time.time())
        self._apply_saved_selection()
        self._apply_mode(self.settings.get("mode", "rule"))

        # 校园网守护：默认关（没账号密码时开着只会每 30 秒刷一条「没填账号」）。
        # 开了以后掉线自动重登，登完把因为没过认证而让路的系统代理接回来。
        if self.settings.get("campus_enabled", False):
            try:
                campus.start(self)
                log.info("校园网守护已启动（provider=%s，间隔 %ss）",
                         self.settings.get("campus_provider", "auto"),
                         self.settings.get("campus_interval", 30))
            except Exception as e:  # noqa: BLE001
                log.warning("校园网守护启动失败: %s", e)

        # 本地 OCR 桥：DSH 那边选「阿里云·OCR路由」时，图片先送到
        # 127.0.0.1:8791 换成文字。那个 node 进程和本程序没关系，但它死掉时
        # 症状是「模型不可用」——用户会以为是节点问题。端口没人听就拉起来，
        # 之后交给自检线程；没装 ocr-router 的机器只留一条日志，不算故障。
        _ob_dir = str(self.settings.get("ocr_bridge_dir") or "") or None
        if self.settings.get("ocr_bridge", True) and not ocrbridge.installed(_ob_dir):
            # 绝大多数用户的电脑上根本没有 ocr-router：不起守护线程，也不算故障，
            # 面板上显示「未安装」。以前这里照样起守护，日志一小时一条「未启动」。
            log.info("OCR 桥：这台电脑没装 ocr-router，跳过守护（用不到可以不管）")
        elif self.settings.get("ocr_bridge", True):
            try:
                _ob_port = int(self.settings.get("ocr_bridge_port", 8791) or 8791)
                _ob_ok, _ob_why = ocrbridge.ensure(dir=_ob_dir, port=_ob_port)
                self._set(ocr_bridge_ok=_ob_ok, ocr_bridge_reason=_ob_why)
                if _ob_ok:
                    log.info("OCR 桥就绪：127.0.0.1:%s（%s）", _ob_port, _ob_why)
                else:
                    log.info("OCR 桥未启用：%s", _ob_why)
                ocrbridge.watch(
                    interval=int(self.settings.get("ocr_bridge_interval", 30) or 30),
                    dir=_ob_dir, port=_ob_port,
                    enabled=lambda: bool(self.settings.get("ocr_bridge", True)),
                    on_change=lambda ok, why: self._set(ocr_bridge_ok=ok, ocr_bridge_reason=why),
                )
            except Exception as e:  # noqa: BLE001
                log.warning("OCR 桥守护启动失败: %s", e)

        if self.settings.get("system_proxy", True):
            # 开机/刚连上 WiFi 时，校园网这类网络往往还没过门户认证。
            # 这时候接管系统代理等于把浏览器锁死：认证页自己都要走代理，
            # 而代理指向的内核此刻一个节点都不通。先探一下，不通就先让路，
            # 通了以后 _loop_health 会自动接回来。
            blocked, why = netguard.portal_status()
            if blocked:
                log.warning("网络尚未就绪（%s），本次先不接管系统代理", why)
                self._set(sysproxy=False, sysproxy_hold=True)
                self.notify(netguard.portal_hint(why))
            else:
                self.toggle_system_proxy(True, silent=True)

        self.refresh_now()
        try:
            self._net_id = tuple(hotspot.net_id())
        except Exception:  # noqa: BLE001
            self._net_id = ()
        self._sync_ai_node()
        self._sync_scene_nodes()
        # git 的全局代理经常停留在「上一次那个客户端」的端口上，初始化时对齐一次
        self.sync_git_proxy()
        self._start_loops()
        self._set(phase="运行中", busy="")
        log.info("启动完成，端口 %s", _int(self.settings.get("mixed_port"), 7891, 1024, 65535))
        return True

    # ══════════ 总开关（连接 / 断开，不退出进程）══════════
    def power(self, on: bool) -> dict[str, Any]:
        """界面最上面那个大开关。

        和 shutdown() 的区别：这里**不置 self._stop**，所以线程还活着，
        再点一次「连接」能马上起来。shutdown() 是给退出程序用的，一旦调过，
        _stop 就永久置位，之后 start() 起的线程会立刻退出。
        """
        if self._power_busy:
            return {"ok": False, "on": not on, "error": "正在切换，稍等一秒"}
        self._power_busy = True
        try:
            if on:
                if self.kernel.running():
                    return {"ok": True, "on": True, "error": ""}
                ok = self.start()
                return {
                    "ok": bool(ok),
                    "on": bool(ok) and self.kernel.running(),
                    "error": "" if ok else (self.state.get("error") or "启动失败"),
                }
            self._set(busy="断开中")
            try:
                if self.settings.get("system_proxy", True):
                    sysproxy.disable()
                    self._set(sysproxy=False)
            except Exception as e:  # noqa: BLE001
                log.warning("断开时还原系统代理失败: %s", e)
            self.kernel.stop()
            self._cleanup_proxy_env("断开时")
            self._set(phase="已断开", kernel_ok=False, busy="", sysproxy_hold=False)
            log.info("已断开代理（进程仍在运行）")
            return {"ok": True, "on": False, "error": ""}
        except Exception as e:  # noqa: BLE001
            log.exception("总开关操作失败")
            self._set(busy="")
            return {"ok": False, "on": not on, "error": f"{type(e).__name__}: {e}"}
        finally:
            self._power_busy = False

    # ══════════ AI 专项（Claude Code / Codex）══════════
    def topo(self) -> dict[str, Any]:
        """链路拓扑：用户端 → 代理入口 → 落地出口。

        没测过出口 IP 时退一步，用节点的真实地址（订阅里的 server 域名解析
        到的那台机器）当终点，这样拓扑不会空着。
        """
        from . import geolink

        node = self.state.get("group_now") or ""
        pu = (self.state.get("purity") or {}).get(node) or {}
        local = geolink.own_ip()
        ent = geolink.entry(node) if node else None

        ext = geolink.exit_point(pu.get("ip") or "")
        kind = "exit"
        hint = ""
        if not ext:
            # ① 纯净度里有经纬度（查过 IP 画像）就直接用
            if pu.get("lat") is not None and pu.get("lon") is not None:
                ext = {
                    "ip": pu.get("ip") or "",
                    "city": pu.get("city") or "",
                    "cc": (pu.get("cc") or "").upper(),
                    "lat": pu.get("lat"),
                    "lon": pu.get("lon"),
                    "isp": pu.get("asn") or "",
                    "estimated": True,
                }
                kind = "node_ip"
                hint = "落地出口未实测，这条线画到节点 IP 的真实位置"
            # ② 退到入口机房本身（同一台机器就是节点地址）
            elif ent:
                ext = dict(ent, estimated=True)
                kind = "entry_ip"
                hint = "还没测出口 IP，先指向节点服务器地址；点「测出口 IP」可精确到落地城市"

        return {
            "node": node,
            "delay": (self.state.get("delays") or {}).get(node),
            "server": geolink.server_of(node),
            "points": {"local": local, "entry": ent, "exit": ext},
            "exit_kind": kind if ext else "",
            "ready": bool(local and ent and ext),
            "hint": hint or ("" if ext else "还没有落地 IP：先点节点列表的「测当前纯净度」或 AI 卡的「测出口 IP」"),
        }

    def ai_status(self) -> dict[str, Any]:
        """AI 稳定组的实时状态（便宜，可每轮轮询）。"""
        proxies = self.state.get("proxies") or {}
        g = proxies.get(configgen.AI_GROUP) or {}
        cur = g.get("now") or ""
        delays = self.state.get("delays") or {}
        pu = (self.state.get("purity") or {}).get(cur) or {}
        cc = (pu.get("cc") or "").upper()
        if not cc and cur:
            # 没测过纯净度时，退回到「节点名解析出的国家」，让时区提示也能用
            try:
                from .webui import _region_of  # 运行时导入，避开循环依赖
                cc = (_region_of(cur)[2] or "").upper()
            except Exception:  # noqa: BLE001
                cc = ""
        tz_bad, tz_msg = disguise.tz_risk(cc) if cc else (False, "")
        local_off = disguise.local_offset_hours()
        return {
            "enabled": bool(self.settings.get("ai_enabled", True)),
            "pin": bool(self.settings.get("ai_pin", False)),
            "group": configgen.AI_GROUP,
            "node": cur,
            "delay": delays.get(cur),
            "purity": pu.get("score"),
            "purity_grade": pu.get("grade"),
            "exit_cc": cc,
            "exit_ip": pu.get("ip"),
            "utc8": cc in disguise.UTC8_CC,
            "tz_bad": tz_bad,
            "tz_msg": tz_msg,
            "sys_tz": f"UTC{local_off:+g}" if local_off is not None else "",
            "node_tz": (f"UTC{disguise.tz_offset_hours(cc):+g}"
                        if disguise.tz_offset_hours(cc) is not None else ""),
            "domains": len(configgen.AI_DOMAINS),
            "members": len(g.get("all") or []),
            "recommended": disguise.RECOMMENDED[:6],
        }

    # ══════════ AI 档案：一个账号一个出口（1.4.0）══════════
    def ai_state(self) -> dict[str, Any]:
        """档案 + 出口画像 + 探针的合成视图。

        面板每秒轮询一次 /api/state，所以这里必须便宜：3 秒内的结果直接复用。
        真实开销在读 ai_accounts.json、ai_exitmap.json、ai_probe_cache.json 三个
        文件上，而它们的更新周期是分钟级，每秒重读纯属浪费。
        """
        now = time.time()
        cache = getattr(self, "_ai_state_cache", None)
        if cache and now - cache[0] < 3.0:
            return cache[1]
        st = self.ai_sticky.state()
        self._ai_state_cache = (now, st)
        return st

    def ai_apply(self, why: str = "") -> tuple[bool, str]:
        """把档案/画像的改动落进内核配置并热载。

        档案组和它的 listener 都是配置文件的一部分：只改 ai_accounts.json 不动
        配置，界面上会多出一个「已锁定」的档案，而内核里根本没有它的组和端口，
        用户在 claude 里配置的那个本地端口直接连不上。
        没有订阅缓存时不去碰内核 —— 没有底稿硬写只会把现有配置写坏。
        """
        try:
            cached = subscription.load_cache()
        except Exception as e:  # noqa: BLE001
            log.debug("读订阅缓存失败: %s", e)
            cached = None
        if not cached:
            return False, "没有订阅缓存：先把订阅拉下来，再改档案"
        try:
            sub = subscription.normalize(cached)
            path = configgen.write(self._build_cfg(sub))
            if self.kernel.running():
                self.api.reload(path)
                self.refresh_now()
        except Exception as e:  # noqa: BLE001
            log.warning("应用 AI 档案失败: %s", e)
            return False, f"{type(e).__name__}: {e}"
        log.info("AI 档案已同步到配置%s：%d 个档案", f"（{why}）" if why else "",
                 len(self.ai_sticky.profiles()))
        return True, ""

    def ai_profile_save(self, patch: dict[str, Any]) -> tuple[bool, str]:
        """新建或局部更新档案，然后同步配置。

        第二个返回值不是"失败"，而是"档案存了但配置没同步"的原因 —— 这种情况
        仍然算保存成功，让用户能继续编辑，只是要告诉他内核里还没有这个组。
        """
        db = self.ai_sticky.db
        patch = dict(patch or {})
        pid = str(patch.get("id") or "").strip().lower()
        if not pid:
            # 没给 id 就按服务起名：openai、openai-2 …… 用户记不住随机串，
            # 而 id 会变成组名（AI-openai）与端口名，必须是 slug。
            raw = str(patch.get("service") or "custom").strip().lower()
            base = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-") or "custom"
            pid, i = base, 2
            while aiaccounts.get(db, pid) is not None:
                pid = f"{base}-{i}"
                i += 1
        patch["id"] = pid
        ok, err, prof = aiaccounts.upsert(db, patch)
        if not ok:
            return False, err
        self.ai_sticky.reload()
        if prof is not None and prof.get("locked_ip"):
            # 锁着的时候新建：画像里该 IP 的节点就是它的合法池子
            aiaccounts.refresh_pool(prof, self.ai_sticky.exitmap())
            aiaccounts.save(db)
        ok2, why = self.ai_apply(f"保存档案 {pid}")
        return True, ("" if ok2 else f"档案已保存，但配置没同步：{why}")

    def ai_profile_delete(self, pid: str) -> tuple[bool, str]:
        ok, err = aiaccounts.remove(self.ai_sticky.db, pid)
        if not ok:
            return False, err
        self.ai_sticky.reload()
        ok2, why = self.ai_apply(f"删除档案 {pid}")
        return True, ("" if ok2 else f"档案已删除，但配置没同步：{why}")

    def ai_profile_lock(self, pid: str, ip: str = "") -> tuple[bool, str]:
        """把档案钉死在一个出口 IP 上。不传 ip 就用当前实测出口。"""
        prof = aiaccounts.get(self.ai_sticky.db, pid)
        if not prof:
            return False, "没有这个档案"
        if not ip:
            ip = self.ai_sticky.exit_ip()
        if not ip:
            # 画像里没有就用实测：锁 IP 是一锤定音的操作，不能靠猜
            try:
                ip = str((ai_exitmap.trace_exit(self.ai_sticky.port) or {}).get("ip") or "")
            except Exception as e:  # noqa: BLE001
                log.debug("实测出口失败: %s", e)
                ip = ""
        if not ip:
            return False, "还不知道当前出口 IP：先重建一次出口画像，或手动填一个"
        ok, err = aiaccounts.lock(prof, ip)
        if not ok:
            return False, err
        aiaccounts.refresh_pool(prof, self.ai_sticky.exitmap())
        aiaccounts.save(self.ai_sticky.db)
        self.ai_sticky.reload()
        ok2, why = self.ai_apply(f"锁定 {pid} → {ip}")
        return True, ("" if ok2 else f"已锁定，但配置没同步：{why}")

    def ai_profile_unlock(self, pid: str, reason: str = "") -> tuple[bool, str]:
        prof = aiaccounts.get(self.ai_sticky.db, pid)
        if not prof:
            return False, "没有这个档案"
        ok, err = aiaccounts.unlock(prof, reason or "用户手动解锁")
        if not ok:
            return False, err
        aiaccounts.save(self.ai_sticky.db)
        self.ai_sticky.reload()
        ok2, why = self.ai_apply(f"解锁 {pid}")
        return True, ("" if ok2 else f"已解锁，但配置没同步：{why}")

    def ai_exitmap_build(self) -> dict[str, Any]:
        """重建出口画像（后台）。会逐个节点切换，跑完切回原节点。"""
        if self.ai_sticky.building:
            return {"ok": False, "error": "画像正在重建，等它跑完"}
        # group_all 是主组的**全部成员**，里面混着子组（♻️自动选择 / 🇸🇬狮城节点 …）。
        # 子组也能被 select，但探针走的是子组当时的选择，会把多个组名映射到同一个 IP，
        # 白白多花几轮还污染聚类。这里只留真节点 —— 与 app.py:1661 的过滤同一条规矩。
        proxies = self.state.get("proxies") or {}
        _groups = ("selector", "urltest", "fallback", "loadbalance", "relay",
                   "direct", "reject", "compatible")
        nodes = [str(n) for n in (self.state.get("group_all") or [])
                 if str(n).strip()
                 and str((proxies.get(n) or {}).get("type", "")).lower() not in _groups]
        if not nodes:
            return {"ok": False, "error": "还没有节点列表：先让内核起来并选中一个订阅"}
        group = str(self.settings.get("main_group") or "节点选择")
        self._spawn("ai-exitmap", lambda: self.ai_sticky.rebuild(nodes, group))
        return {"ok": True, "queued": len(nodes), "group": group}

    def ai_consist(self, pid: str = "") -> dict[str, Any]:
        """环境自洽体检：时区 / 语言 / 字体 / 中转域名。不联网。"""
        prof = aiaccounts.get(self.ai_sticky.db, pid) if pid else None
        service = str((prof or {}).get("service") or "anthropic")
        try:
            fp = disguise.read_fingerprint()
        except Exception as e:  # noqa: BLE001
            log.debug("读系统指纹失败: %s", e)
            fp = None
        loc = str(self.ai_status().get("exit_cc") or "")
        return aiconsist.check(service, loc, fp=fp)

    def ai_consist_apply(self, action: str, pid: str = "") -> tuple[bool, str]:
        loc = str(self.ai_status().get("exit_cc") or "")
        return aiconsist.apply(action, loc)

    def ai_view_set(self, view: str) -> tuple[bool, str]:
        v = str(view or "").strip().lower()
        if v not in ("simple", "pro"):
            return False, "视图只能是 simple（简单）或 pro（专业）"
        self.settings["ai_view"] = v
        self.settings.save()
        return True, ""

    def ai_sticky_set(self, on: bool) -> tuple[bool, str]:
        self.settings["ai_sticky"] = bool(on)
        self.settings.save()
        log.info("AI 出口守护已%s", "开启" if on else "关闭")
        return True, ""

    def set_ai_node(self, name: str) -> tuple[bool, str]:
        name = (name or "").strip()
        if not name:
            return False, "缺少节点名"
        self.settings["ai_node"] = name
        self.settings.save()
        try:
            self.api.select(configgen.AI_GROUP, name)
        except ApiError as e:
            return False, f"切换失败：{e}"
        self.notify(f"AI 专用节点：{name}")
        self.refresh_now()
        return True, ""

    def set_ai_pin(self, on: bool) -> tuple[bool, str]:
        """AI 节点锁定：开启后自愈/优选都不再改 AI 组，只随手动选择变。

        截图里那个「选了美国 01 过一会儿自己变成别的」就是 _heal_ai 干的：
        AI 探测连续失败 2 次就换节点。对不登录 AI 服务的人来说无所谓，
        对已经登录 ChatGPT / Claude 的账号来说，换节点 = 换出口 IP = 重新过风控。
        这个开关让用户自己选：稳定优先，还是自动恢复优先。
        """
        self.settings["ai_pin"] = bool(on)
        if on:
            # 固定"此刻真正在用的那个"，别让开关一开就被 _sync_ai_node 换掉
            cur = str(self.settings.get("ai_node") or "")
            now = str((self.state.get("proxies") or {}).get(
                configgen.AI_GROUP, {}).get("now") or "")
            if now and now != configgen.AI_GROUP:
                cur = now
            if cur:
                self.settings["ai_node"] = cur
                try:
                    self.api.select(configgen.AI_GROUP, cur)
                except ApiError:
                    pass
        self.settings.save()
        log.info("AI 节点锁定：%s（%s）", "开启" if on else "关闭",
                 self.settings.get("ai_node") or "未选")
        self.notify("AI 节点已锁定，不再自动切换" if on else "AI 节点恢复自动选择")
        return True, ""

    def _sync_ai_node(self) -> None:
        """AI 组钉一个「不会被 OpenAI 拒绝」的节点。

        原版钉的是当前主组节点，图的是「别让 AI 组空着」。但在手机热点 +
        这家机场的组合下主组多半停在香港，而香港落地在握手阶段就被 OpenAI
        RST —— 一钉就钉在必然失败的位置上，自愈再多次也只是在香港里换。
        所以改成：ai_node 为空、或属于封锁地区时，从 AI 组里挑非封锁地区
        里延迟最低的那个。
        """
        if not self.settings.get("ai_enabled", True):
            return
        cur = str(self.settings.get("ai_node") or "")
        # 用户已把 AI 节点锁死（ai_pin）：只把它同步进组，不重新挑。
        # 否则切主节点 / 启动时会被 _sync_ai_node 按"最低延迟"换掉，
        # 用户看到的就是"选好的美国 01 又自己变了"。
        if self.settings.get("ai_pin"):
            if cur:
                try:
                    self.api.select(configgen.AI_GROUP, cur)
                except ApiError:
                    pass
                return
        if cur and not hotspot.is_blocked_region(cur, self.settings):
            try:
                self.api.select(configgen.AI_GROUP, cur)
            except ApiError:
                pass
            return
        # 先实测：对 api.openai.com 真能通的才算候选，地区只作兜底
        measured = []
        if self.kernel.running():
            measured = [n for _ms, n in self.ai_ranking(limit=6)
                        if n != configgen.AI_GROUP]
        if measured:
            log.info("AI 节点为空或落在封锁地区，按实测改钉 %s", measured[0])
            self.set_ai_node(measured[0])
            return
        proxies = self.state.get("proxies") or {}
        g = proxies.get(configgen.AI_GROUP) or {}
        names = [str(m) for m in (g.get("all") or [])
                 if m and str(m) != configgen.AI_GROUP]
        pool = [n for n in names if not hotspot.is_blocked_region(n, self.settings)]
        if not pool:
            return
        delays = self.state.get("delays") or {}
        pool.sort(key=lambda k: (hotspot.region_rank(k, self.settings),
                                 delays.get(k) or 99999))
        log.info("AI 节点为空或落在封锁地区，改钉 %s", pool[0])
        self.set_ai_node(pool[0])

    def set_ai_enabled(self, on: bool) -> tuple[bool, str]:
        self.settings["ai_enabled"] = bool(on)
        self.settings.save()
        cached = subscription.load_cache()
        if not cached:
            return False, "没有订阅缓存"
        sub = subscription.normalize(cached)
        cfg = self._build_cfg(sub)
        path = configgen.write(cfg)
        if self.kernel.running():
            try:
                self.api.reload(path)
            except ApiError as e:
                return False, f"重载失败：{e}"
            self._apply_saved_selection()
            if on:
                self._sync_ai_node()
            self.refresh_now()
        self.notify("已启用 AI 专用通道" if on else "已关闭 AI 专用通道")
        return True, ""

    # ══════════ 场景加速（Steam / GitHub）══════════
    def _delay_map(self) -> dict[str, int]:
        """上次测速的真实结果（{节点名: 毫秒}），生成场景组时按它排优先级。"""
        with self._lock:
            d = dict(self.state.get("delays") or {})
        return {str(k): _int(v, 0, 1) for k, v in d.items() if _int(v, 0, 1) > 0}

    def scenes_status(self) -> list[dict[str, Any]]:
        """模块列表的实时状态（每轮轮询都调，保持便宜）。

        kind=scene 的模块会真的在核心里建组：给出组名 / 当前出口 / 自动子组 /
        钉住的节点。kind=rule 的模块只产规则、不建组，所以 active 恒为 False。
        """
        proxies = self.state.get("proxies") or {}
        delays = self.state.get("delays") or {}
        main_now = str(self.state.get("group_now") or "")
        out: list[dict[str, Any]] = []
        for sc in modules_mod.load_all():
            name = sc["title"]
            g = proxies.get(name) or {}
            cur = str(g.get("now") or "")
            members = [str(m) for m in (g.get("all") or []) if m and str(m) != name]
            # 自动子组：select 的 now 会是 "GitHub 自动"，真正的出口在
            # 那个 fallback 组的 now 里。界面上要显示真实节点，不然用户
            # 只知道「在自动」，不知道自动跳到了哪台机器。
            aname = configgen.auto_name(sc) if (sc.get("group") or {}).get("auto") else ""
            auto_g = (proxies.get(aname) or {}) if aname else {}
            real = str(auto_g.get("now") or "") if (aname and cur == aname) else cur
            mt = sc.get("match") or {}
            out.append({
                "key": sc["key"],
                "title": name,
                "desc": sc.get("desc", ""),
                "kind": sc.get("kind", "scene"),
                "icon": sc.get("icon", ""),
                "builtin": bool(sc.get("builtin")),
                "enabled": bool(sc.get("enabled", True)),
                "active": bool(g),          # 内核里真有这个组（关掉/无节点时没有）
                "node": cur,
                "exit": real,               # 真实出口节点
                "auto": bool(auto_g),        # 有没有自动子组
                "auto_name": aname if auto_g else "",
                "auto_members": len([m for m in (auto_g.get("all") or []) if m]),
                "pinned": str(sc.get("pinned") or ""),
                "delay": delays.get(real),
                "members": len(members),
                "domains": (len(mt.get("domains") or []) + len(mt.get("rules") or [])
                            + len(mt.get("cidrs") or [])),
                "target": str((sc.get("group") or {}).get("target") or ""),
                "main": main_now,
            })
        return out

    def set_scene_node(self, key: str, name: str) -> tuple[bool, str]:
        """把某个模块的出口钉到指定节点（写进模块文件，不再进 settings）。"""
        sc = modules_mod.load(key)
        if not sc:
            return False, f"未知模块：{key}"
        if sc.get("kind") != "scene":
            return False, "纯规则模块没有出口，不能钉节点"
        name = (name or "").strip()
        if not name:
            return False, "缺少节点名"
        ok, err = modules_mod.update(key, pinned=name)
        if not ok:
            return False, err
        try:
            self.api.select(sc["title"], name)
        except ApiError as e:
            return False, f"切换失败：{e}"
        self.notify(f"{sc['title']}：{name}")
        self.refresh_now()
        return True, ""

    def set_scene_enabled(self, key: str, on: bool) -> tuple[bool, str]:
        sc = modules_mod.load(key)
        if not sc:
            return False, f"未知模块：{key}"
        ok, err = modules_mod.update(key, enabled=bool(on))
        if not ok:
            return False, err
        ok, err = self._rebuild_from_modules(f"已{'启用' if on else '关闭'}{sc['title']}")
        return (True, "") if ok else (False, err)

    def _rebuild_from_modules(self, notify: str = "") -> tuple[bool, str]:
        """模块数据变了之后重建配置并热重载。

        只 reload 不重启内核：重启会断掉所有连接，而模块改动（加个域名、
        关一个组）本质上只是换了一份规则表，reload 就够。
        """
        cached = subscription.load_cache()
        if not cached:
            return False, "没有订阅缓存，无法重建配置"
        sub = subscription.normalize(cached)
        cfg = self._build_cfg(sub)
        path = configgen.write(cfg)
        if self.kernel.running():
            try:
                self.api.reload(path)
            except ApiError as e:
                return False, f"重载失败：{e}"
            self._apply_saved_selection()
            self._sync_scene_nodes()
            self.refresh_now()
        if notify:
            self.notify(notify)
        return True, ""

    def _pin(self, key: str, name: str) -> None:
        """把钉住的节点写回模块文件（失败只记日志：选节点已经生效了）。"""
        ok, err = modules_mod.update(key, pinned=name)
        if not ok:
            log.warning("写回模块 %s 的钉节点失败: %s", key, err)

    def _sync_scene_nodes(self) -> None:
        """把场景组的出口钉到一个真实存在的节点上。

        钉的值可能来自上一个订阅（换机场后节点名全变了），也可能是被删掉的
        节点 —— 这时组里还留着别的成员，但 select 的 now 会指向不存在的名字，
        流量按 DIRECT 走，用户看到的就是「开了加速反而更慢」。所以每次重建
        配置后都校验一遍，失效就从组头（偏好地区）挑一个。
        """
        proxies = self.state.get("proxies") or {}
        for sc in modules_mod.load_all():
            if not bool(sc.get("enabled", True)) or sc.get("kind") != "scene":
                continue
            g = proxies.get(sc["title"]) or {}
            members = [str(m) for m in (g.get("all") or []) if m and str(m) != sc["title"]]
            if not members:
                continue
            pinned = str(sc.get("pinned") or "")
            # 钉住的节点要是已经测不通（机场节点大面积失效的常态），就别死抱着它，
            # 直接退回自动组 —— 那正是「GitHub 组锁死在挂掉的香港-IEPL 01」的解法
            auto_n = configgen.auto_name(sc) if (sc.get("group") or {}).get("auto") else ""
            alive = self._delay_map()
            if (auto_n and auto_n in members and pinned and pinned != auto_n
                    and alive and pinned not in alive):
                log.info("%s 钉住的 %s 没有测速数据，改走 %s", sc["title"], pinned, auto_n)
                self._pin(sc["key"], auto_n)
                pinned = auto_n
            if pinned not in members:
                pick = members[0]
                log.info("%s 原钉节点 %r 不在成员里，改钉 %s", sc["title"], pinned, pick)
                self._pin(sc["key"], pick)
                pinned = pick
            try:
                self.api.select(sc["title"], pinned)
            except ApiError as e:
                log.info("%s 选节点失败: %s", sc["title"], e)

    # ══════════ 模块管理（面板 / AI 接口共用同一套实现）══════════
    # 一条原则：改了数据就立刻重建配置，用户不用记得「还要重启一下」。
    def modules_status(self) -> list[dict[str, Any]]:
        return modules_mod.summary()

    def module_get(self, key: str) -> dict[str, Any] | None:
        return modules_mod.load(key)

    def _sub_group_names(self) -> set[str]:
        """订阅里已有的策略组名 + 节点名，给模块组名查重。

        为什么连节点名一起查：mihomo 里组名和节点名共用同一个命名空间，模块建一个
        和节点同名的组，整份配置会被内核拒（duplicate name），表现是内核起不来。
        只查 proxy-groups 会漏掉这一类。缓存读不到就返回空集合，绝不因此拦住保存。
        """
        try:
            cached = subscription.load_cache() or {}
        except Exception as e:  # noqa: BLE001
            log.debug("读取订阅缓存失败（组名查重跳过）: %s", e)
            return set()
        names: set[str] = set()
        for key in ("proxy-groups", "proxies"):
            for it in cached.get(key) or []:
                if not isinstance(it, dict):
                    continue
                n = str(it.get("name") or "").strip()
                if n:
                    names.add(n)
        return names

    def module_save(self, payload: Any) -> tuple[bool, str]:
        """新建 / 覆盖一个模块。

        payload 可以是模块对象本身，也可以是 {module: {...}}（前端两种都发）。
        校验失败直接返回原因，不落盘 —— 坏配置一旦写进去，下次启动内核就起不来。
        """
        mod = payload.get("module") if isinstance(payload, dict) and isinstance(payload.get("module"), dict) else payload
        if not isinstance(mod, dict):
            return False, "需要模块对象"
        # 带上订阅里的组名/节点名：重名会让内核整份配置起不来，必须在此之前拦住
        ok, err = modules_mod.save(mod, self._sub_group_names())
        if not ok:
            return False, err
        title = str((modules_mod.load(str(mod.get("key") or "")) or {}).get("title") or mod.get("title") or "")
        ok2, err2 = self._rebuild_from_modules(f"模块已保存：{title}")
        return (True, "") if ok2 else (False, f"已保存，但重建配置失败：{err2}")

    # ══════════ 直连白名单（1.3.1）══════════
    # 一个固定 key 的 rule 型模块，不是另一套存储：改了数据照样走
    # _rebuild_from_modules 重建配置，订阅更新/升级都带不走。
    def direct_list(self) -> list[str]:
        return modules_mod.direct_domains()

    def direct_add(self, domain: Any) -> tuple[bool, str]:
        before = len(self.direct_list())
        ok, err = modules_mod.direct_add(domain)
        if not ok:
            return False, err
        # 重复添加不重建配置：白名单没变，重建只会白白 reload 一次内核
        if len(self.direct_list()) == before:
            return True, ""
        d = modules_mod._domain(modules_mod.extract_host(domain)) or ""
        return self._rebuild_from_modules(f"已设为直连：{d}")

    def direct_add_many(self, items: list[Any]) -> tuple[list[str], list[str], str]:
        """一次粘贴多个域名 / 网址：只重建一次配置。返回 (新加入, 认不出, 重建错误)。"""
        added, bad = modules_mod.direct_add_many(items)
        if not added:
            return added, bad, ""
        ok, err = self._rebuild_from_modules("已设为直连：" + "、".join(added))
        return added, bad, ("" if ok else err)

    def direct_remove(self, domain: Any) -> tuple[bool, str]:
        ok, err = modules_mod.direct_remove(domain)
        if not ok:
            return False, err
        d = modules_mod._domain(domain) or ""
        return self._rebuild_from_modules(f"已取消直连：{d}")

    def module_delete(self, key: str) -> tuple[bool, str]:
        key = (key or "").strip().lower()
        mod = modules_mod.load(key)
        if not mod:
            return False, f"未知模块：{key}"
        ok, err = modules_mod.remove(key)
        if not ok:
            return False, err
        ok2, err2 = self._rebuild_from_modules(f"模块已删除：{mod['title']}")
        return (True, "") if ok2 else (False, f"已删除，但重建配置失败：{err2}")

    def module_reset(self) -> tuple[bool, str]:
        n = modules_mod.reset_builtins()
        ok, err = self._rebuild_from_modules(f"已恢复 {n} 个内置模块")
        return (True, "") if ok else (False, err)

    def module_export(self) -> dict[str, Any]:
        return modules_mod.export_all()

    def module_import(self, payload: Any) -> tuple[bool, str]:
        ok_n, errs = modules_mod.import_all(payload)
        if not ok_n:
            return False, "；".join(errs[:4]) or "没有可导入的模块"
        ok, err = self._rebuild_from_modules(f"已导入 {ok_n} 个模块")
        tail = f"（{len(errs)} 个跳过：{'；'.join(errs[:2])}）" if errs else ""
        return (True, tail) if ok else (False, f"已导入，但重建配置失败：{err}")

    # ══════════ GitHub 特化：自检 + git 代理对齐 ══════════
    # 实现整体搬到 vpntray/github_ops.GithubOps（约 200 行），这里只保留原有
    # 入口名做转发：webui / 测试 / 外部脚本调的还是 App.github_check 等，
    # 公开 API 一个都没变。
    GITHUB_PROBES = github_ops.GITHUB_PROBES
    _GIT_PROXY_RE = github_ops.GIT_PROXY_RE

    def _git_exe(self) -> str:
        return self.gh.git_exe()

    def _git_env(self, port: int) -> dict[str, str]:
        return self.gh.git_env(port)

    def git_probe(self, port: int | None = None) -> dict[str, Any]:
        return self.gh.git_probe(port)

    def _probe_github(self, port: int) -> list[dict[str, Any]]:
        return self.gh.probe_web(port)

    def github_check(self, heal: bool = True) -> dict[str, Any]:
        return self.gh.check(heal)

    def sync_git_proxy(self) -> str:
        return self.gh.sync_proxy()

    def github_check_bg(self, heal: bool | None = None) -> dict[str, Any]:
        """异步版自检：五条链路 + git 实测要跑几十秒，不能占着 HTTP 线程。

        前端拿到 {ok: True, queued: True} 后轮询 /api/state 的 gh_busy，
        结果照旧落在 state["github"] 里（字段没变，前端渲染逻辑不用改）。
        """
        with self._gh_lock:
            if self._github_busy:
                return {"ok": False, "busy": True, "error": "自检正在进行，稍等"}
            self._github_busy = True
        self._set(gh_busy=True)

        def run() -> None:
            try:
                res = self.github_check(
                    heal=bool(self.settings.get("github_heal", True)) if heal is None else heal)
                bad = [i for i in (res.get("items") or []) if not i.get("ok")]
                log.info("GitHub 自检完成：ok=%s，不通 %d 项", res.get("ok"), len(bad))
            except Exception as e:  # noqa: BLE001
                log.exception("GitHub 自检失败: %s", e)
            finally:
                with self._gh_lock:
                    self._github_busy = False
                self._set(gh_busy=False)

        self._spawn("github-check", run)
        return {"ok": True, "queued": True}


    def subscriptions(self) -> list[dict[str, Any]]:
        """订阅列表（老版本只有 sub_url，这里自动迁移成一条）。"""
        subs = self.settings.get("subs") or []
        if not isinstance(subs, list):
            subs = []
        if not subs:
            url = (self.settings.get("sub_url") or "").strip()
            if url:
                subs = [{"name": "订阅 1", "url": url, "info": {}, "nodes": 0, "updated": 0}]
                self.settings["subs"] = subs
                self.settings["sub_active"] = 0
                self.settings.save()
        # 老配置里 info 可能是「剩余流量：xx」这类字符串列表，也可能干脆是脏值。
        # 统一收敛成 dict，否则 build_state / _sub_usable 里的 .get 会抛
        # AttributeError: 'list' object has no attribute 'get'，整个面板 500。
        for s in subs:
            if isinstance(s, dict) and not isinstance(s.get("info"), dict):
                raw = s.get("info")
                s["info"] = subscription.parse_info(raw if isinstance(raw, list) else [])
        return subs

    def active_sub(self) -> dict[str, Any]:
        subs = self.subscriptions()
        if not subs:
            return {}
        try:
            i = int(self.settings.get("sub_active") or 0)
        except (TypeError, ValueError):
            i = 0
        if not 0 <= i < len(subs):
            i = 0
            self.settings["sub_active"] = 0
        return subs[i]

    # ══════════ 合并模式（同一机场多个账号，共用一套节点名）══════════
    SUB_LEFT_MIN = 0.3      # 剩余不足 0.3 GB 视为耗尽

    def sub_mode(self) -> str:
        return "merge" if self.settings.get("sub_mode") == "merge" else "single"

    def set_sub_mode(self, mode: str) -> tuple[bool, str]:
        mode = "merge" if mode == "merge" else "single"
        self.settings["sub_mode"] = mode
        self.settings.save()
        log.info("订阅模式 -> %s", mode)
        if mode == "merge":
            self._spawn("sub-info", self.refresh_sub_infos)
            self._spawn("sub-health", self.check_sub_health)
        self.notify("已开启合并模式：一个账号跑完自动换下一个" if mode == "merge"
                    else "已关闭合并模式")
        return True, ""

    @staticmethod
    def _sub_usable(sub: dict[str, Any]) -> tuple[bool, str]:
        """这条订阅还能不能用：(可用?, 原因)"""
        info = sub.get("info") or {}
        left = info.get("traffic_left_gb")
        days = info.get("days_left")
        if days is not None and days <= 0:
            return False, "已过期"
        if left is not None and left <= App.SUB_LEFT_MIN:
            return False, "流量已用尽"
        # 既没节点数、又读不到流量 → 这条多半是链接失效了
        if not sub.get("nodes") and left is None:
            return False, "还没拉到节点"
        return True, ""

    def sub_pool(self) -> list[dict[str, Any]]:
        """合并模式下的候选订阅，剩余流量多的排前面。"""
        out = []
        for i, s in enumerate(self.subscriptions()):
            ok, why = self._sub_usable(s)
            if not ok:
                continue
            left = (s.get("info") or {}).get("traffic_left_gb")
            out.append({"i": i, "sub": s, "left": left if left is not None else 1e9})
        out.sort(key=lambda x: x["left"], reverse=True)
        return out

    def refresh_sub_infos(self) -> int:
        """把每条订阅的流量/到期都刷一遍（只读订阅响应头，不下载配置）。

        合并模式下顶上显示的是总和，所以每条都得是新的；顺便也能发现
        「某条已经 0 流量了」，比等节点连不上要早。
        """
        subs = self.subscriptions()
        if not subs:
            return 0
        ua = self.settings.get("sub_ua", "clash.meta")
        port = _int(self.settings.get("mixed_port"), 7891, 1024, 65535)
        changed = 0
        for i, s in enumerate(subs):
            url = (s.get("url") or "").strip()
            if not url:
                continue
            info_new = subscription.fetch_userinfo(url, ua, port)
            if not info_new:
                continue
            info = dict(s.get("info") or {})
            for k, v in info_new.items():
                if v is not None:
                    info[k] = v
            if info != (s.get("info") or {}):
                subs[i]["info"] = info
                changed += 1
        if changed:
            self.settings["subs"] = subs
            self.settings.save()
            log.info("已刷新 %d 条订阅的流量信息", changed)
        return changed

    def check_sub_health(self) -> bool:
        """当前订阅流量耗尽/过期时，自动漂到还有余额的那条。

        同一机场的节点名是一致的，所以切过去之后能把用户原来选的节点
        原样选回来 —— 体感就是「什么都没变，只是又通了」。
        """
        if self.sub_mode() != "merge":
            return False
        subs = self.subscriptions()
        if len(subs) < 2:
            return False
        try:
            cur = int(self.settings.get("sub_active") or 0)
        except (TypeError, ValueError):
            cur = 0
        if not 0 <= cur < len(subs):
            cur = 0
        ok, why = self._sub_usable(subs[cur])
        if ok:
            return False
        pool = self.sub_pool()
        nxt = next((p["i"] for p in pool if p["i"] != cur), None)
        if nxt is None:
            if not ok:
                log.warning("合并模式：所有订阅都不可用（%s）", why)
            return False
        log.info("合并模式：%s（%s）→ 切到 %s", subs[cur].get("name"), why or "手动检查",
                 subs[nxt].get("name"))
        self.notify(f"{subs[cur].get('name')} {why or '不可用'}，已自动切到 {subs[nxt].get('name')}")
        self.use_subscription(nxt, keep_node=True)
        return True

    def set_subscription(self, url: str, name: str = "") -> tuple[bool, str]:
        """存订阅链接并立刻切过去（同一个链接不会重复添加）。"""
        url = (url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            return False, "订阅链接必须以 http:// 或 https:// 开头"
        subs = self.subscriptions()
        for i, s in enumerate(subs):
            if (s.get("url") or "").strip() == url:
                self.settings["sub_active"] = i
                break
        else:
            label = (name or "").strip() or f"订阅 {len(subs) + 1}"
            subs.append({"name": label, "url": url, "info": {}, "nodes": 0, "updated": 0})
            self.settings["sub_active"] = len(subs) - 1
        self.settings["subs"] = subs
        self.settings["sub_url"] = url
        self.settings["sub_hash"] = ""
        self.settings.save()
        self._set(busy="保存订阅", error="")
        try:
            if self.kernel.running():
                ok = self.update_subscription(force=True)
                return ok, "" if ok else (self.state.get("sub_error") or "订阅拉取失败")

            # 内核没跑（首次配置）：走完整启动流程
            ok = self.start()
            if not ok:
                return False, (self.state.get("error") or "启动失败")
            return True, ""
        finally:
            self._set(busy="")

    def use_subscription(self, idx: int, keep_node: bool = False) -> tuple[bool, str]:
        subs = self.subscriptions()
        if not 0 <= idx < len(subs):
            return False, "订阅不存在"
        sub = subs[idx]
        # 同一机场换账号时节点名是通的，记住原来那个，切完再选回去
        prev = (self.state.get("group_now") or "") if keep_node else ""
        self.settings["sub_active"] = idx
        self.settings["sub_url"] = sub.get("url") or ""
        self.settings["sub_hash"] = ""
        self.settings.save()
        log.info("切换订阅 -> %s", sub.get("name"))
        self._set(busy="切换订阅", error="")
        try:
            ok = self.update_subscription(force=True)
            if ok and prev:
                try:
                    cached = subscription.load_cache() or {}
                    names = {p.get("name") for p in (cached.get("proxies") or [])}
                except Exception:  # noqa: BLE001
                    names = set()
                if prev in names:
                    try:
                        self.api.select(self.settings.get("main_group") or "节点选择", prev)
                        log.info("切订阅后恢复节点：%s", prev)
                    except Exception as e:  # noqa: BLE001
                        log.debug("恢复节点失败: %s", e)
            return ok, "" if ok else (self.state.get("sub_error") or "订阅拉取失败")
        except Exception as e:  # noqa: BLE001
            log.exception("切换订阅异常")
            return False, f"切换失败：{e}"
        finally:
            self._set(busy="")

    def remove_subscription(self, idx: int) -> tuple[bool, str]:
        # 用 url 定位而不是下标：并发的 update_subscription 可能刚把列表重排过，
        # 下标会指到另一条上，删错订阅是不可逆的。
        with self._lock:
            subs = [dict(s) for s in self.subscriptions()]
            if not 0 <= idx < len(subs):
                return False, "订阅不存在"
            if len(subs) == 1:
                return False, "至少留一个订阅"
            gone = subs.pop(idx)
            gone_url = (gone.get("url") or "").strip()
            was_active = idx == _int(self.settings.get("sub_active"), 0)
            self.settings["subs"] = subs
            if was_active:
                cur = 0
            else:
                cur = min(_int(self.settings.get("sub_active"), 0), len(subs) - 1)
                if cur < 0:
                    cur = 0
                # 前面的条目被删掉时下标要跟着前移
                if idx < _int(self.settings.get("sub_active"), 0):
                    cur = max(0, _int(self.settings.get("sub_active"), 0) - 1)
            self.settings["sub_active"] = cur
            self.settings["sub_url"] = (subs[cur].get("url") or "") if subs else ""
            self.settings["sub_hash"] = ""
            try:
                self.settings.save()
            except Exception as e:  # noqa: BLE001
                log.warning("保存订阅列表失败: %s", e)
                return False, "保存失败"
        log.info("删除订阅 %s", gone.get("name"))
        if was_active or self.kernel.running():
            self._spawn("sub-update", lambda: self.update_subscription(True))
        return True, ""

    def _cleanup_proxy_env(self, where: str) -> None:
        """还原本软件写进用户环境变量（HKCU Environment 键）的代理变量。

        以前退出只还原 WinINET 系统代理，没管 HTTP_PROXY / HTTPS_PROXY；退出后
        7891 没人监听，Node / Python / git / Codex 等读环境变量的程序会去连死端口，
        表现成「一退出 VPNTray 就连不上网」。断开内核时也一样要清。
        """
        try:
            res = aienv.cleanup_on_exit(_int(self.settings.get("mixed_port"), 7891, 1024, 65535))
            if res.get("ok"):
                if res.get("changed"):
                    log.info("%s：已清理代理环境变量（%s）", where, res.get("note") or "")
            else:
                log.warning("%s：清理代理环境变量失败：%s", where, res.get("error"))
        except Exception as e:  # noqa: BLE001
            log.warning("%s：清理代理环境变量失败: %s", where, e)

    def shutdown(self) -> None:
        with self._lock:
            if self._shutting:
                log.info("退出流程已经在跑了，忽略重复调用")
                return
            self._shutting = True
        log.info("开始退出流程")
        self._stop.set()
        if self.settings.get("system_proxy", True):
            try:
                sysproxy.disable()
            except Exception as e:  # noqa: BLE001
                log.warning("还原系统代理失败: %s", e)
        self.kernel.stop()
        self._cleanup_proxy_env("退出时")
        try:
            dnsguard.stop()
        except Exception as e:  # noqa: BLE001
            log.warning("停止本地 DNS 兜底失败: %s", e)
        try:
            campus.stop()
        except Exception as e:  # noqa: BLE001
            log.warning("停止校园网守护失败: %s", e)
        try:
            ocrbridge.stop()
        except Exception as e:  # noqa: BLE001
            log.warning("停止 OCR 桥自检失败: %s", e)
        try:
            doctor.stop()
        except Exception as e:  # noqa: BLE001
            log.warning("停止诊断内核失败: %s", e)
        for t in self._threads:
            t.join(timeout=2)
        self._threads.clear()

    # ══════════ 订阅 & 配置 ══════════
    def prepare_config(self, initial: bool = False) -> bool:
        """确保有可用配置；没有缓存订阅就先下载。"""
        if not SUB_CACHE.exists():
            if not self.update_subscription(force=True, write_config=False):
                self._set(error=self.state["sub_error"] or "订阅拉取失败")
                return False
        cached = subscription.load_cache()
        if not cached:
            self._set(error="订阅缓存不可用")
            return False
        sub = subscription.normalize(cached)
        cfg = self._build_cfg(sub)
        configgen.write(cfg)
        rules = list(cfg.get("rules") or [])
        main_group = _match_target(rules)
        if not main_group:
            # 兜底：build 意外没给 MATCH 时补一条，否则内核起来后没兜底规则，
            # 而面板也拿不到 main_group。写回磁盘再 _set，保证文件和内存一致。
            main_group = str(self.settings.get("main_group") or "节点选择")
            log.warning("生成的配置里没有 MATCH 规则，已补一条 MATCH,%s", main_group)
            rules.append(f"MATCH,{main_group}")
            cfg["rules"] = rules
            configgen.write(cfg)
        self._set(
            main_group=main_group,
            sub_nodes=len(sub["proxies"]),
            info_nodes=list(sub.get("info") or []),
        )
        return True

    def update_subscription(self, force: bool = False, write_config: bool = True) -> bool:
        url = (self.active_sub() or {}).get("url") or self.settings.get("sub_url", "")
        if not url:
            self._set(sub_error="未配置订阅链接")
            return False
        self._set(busy="更新订阅")
        try:
            # fetch_and_parse：UA 不对就自动换一个再试。市面机场一半按 UA 决定
            # 回 YAML 还是回分享链接列表，写死一个 UA 等于随机挑一半机场不支持。
            raw, parsed, used_ua = subscription.fetch_and_parse(
                url,
                self.settings.get("sub_ua", "clash.meta"),
                _int(self.settings.get("mixed_port"), 7891, 1024, 65535),
            )
            if used_ua != (self.settings.get("sub_ua") or "clash.meta"):
                log.info("这条订阅只认 UA %s，已用它拉取（设置里的 sub_ua 是 %s）",
                         used_ua, self.settings.get("sub_ua"))
            new_hash = subscription.save_cache(raw, parsed)
            changed = new_hash != self.settings.get("sub_hash")
            self.settings["sub_hash"] = new_hash

            # 回填这条订阅的流量/到期/节点数，左上角和订阅列表都靠它
            info_names = [p.get("name") for p in (parsed.get("proxies") or [])
                          if p.get("name") and subscription.is_info_node(p["name"])]
            detail = subscription.parse_info([n for n in info_names if n])
            with self._lock:
                subs = [dict(s) for s in self.subscriptions()]
                i = _int(self.settings.get("sub_active"), 0)
                if not 0 <= i < len(subs):
                    i = 0 if subs else -1
                if i >= 0:
                    # 这次没解析出内容（机场换了格式/临时返回空）就别把好数据抹掉，
                    # 否则左上角和订阅列表会一起变空。
                    if detail:
                        subs[i]["info"] = detail
                    subs[i]["nodes"] = len([p for p in (parsed.get("proxies") or [])
                                            if p.get("name") and not subscription.is_info_node(p["name"])])
                    subs[i]["updated"] = int(time.time())
                    subs[i]["url"] = url
                self.settings["subs"] = subs
                self.settings.save()
            with self._lock:
                self.state["sub_last_ok"] = time.time()
                self.state["sub_last_try"] = time.time()
                self.state["sub_error"] = ""
            log.info("订阅已更新（%s），%d 个节点", "内容变化" if changed else "内容相同", len(parsed["proxies"]))

            if write_config and changed and self.kernel.running():
                sub = subscription.normalize(parsed)
                cfg = self._build_cfg(sub)
                path = configgen.write(cfg)
                self.api.reload(path)
                self._apply_saved_selection()
                self.refresh_now()
                # 换订阅后节点名全变了，场景组的钉选要跟着重新落地
                self._sync_scene_nodes()
                self.notify(f"订阅已更新：{len(sub['proxies'])} 个节点")
            self._set(busy="")
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("订阅更新失败: %s", e)
            with self._lock:
                self.state["sub_error"] = str(e)[:300]
                self.state["sub_last_try"] = time.time()
            self._set(busy="")
            # 这条订阅挂了（0 字节 / 软拒绝 / 网页 / 到期），列表里还有别的就先顶上，
            # 而不是让用户对着「所有节点全挂」自己一条条点。
            return self._sub_fallback(str(e))

    def _sub_fallback(self, reason: str) -> bool:
        """当前订阅拉不动时，试列表里其它订阅（最多 2 条）。

        为什么要有：2026-11 那次「55 个节点全挂」的真因是机场对账号做设备数
        软拒绝 —— 订阅照样 200，只回一个「使用的设备过多」的假节点。软件当时
        只写了 sub_error，用户完全不知道换个订阅就能好。
        """
        if self._sub_fallback_busy:
            return False
        subs = self.subscriptions()
        cur = _int(self.settings.get("sub_active"), 0)
        others = [i for i in range(len(subs)) if i != cur][:2]
        if not others:
            return False
        self._sub_fallback_busy = True
        try:
            for i in others:
                log.warning("订阅「%s」不可用（%s），尝试用「%s」顶上",
                            (subs[cur].get("name") if 0 <= cur < len(subs) else "当前"),
                            reason[:100], subs[i].get("name"))
                ok, _err = self.use_subscription(i, keep_node=True)
                if ok:
                    self.notify("订阅「%s」不可用，已自动切到「%s」"
                                % (subs[cur].get("name") if 0 <= cur < len(subs) else "当前",
                                   subs[i].get("name")))
                    return True
        finally:
            self._sub_fallback_busy = False
        return False

    def _build_cfg(self, sub: dict) -> dict:
        """统一的配置生成入口（带 AI 档案与出口画像）。

        五个调用点原来各写一遍 configgen.build(...)。AI 档案接进来时漏掉一个就会
        出现「界面里有档案、配置里没有它的组」—— 而 listener 指向不存在的组会让
        内核整份 fatal，表现就是所有节点全挂。
        """
        return configgen.build(sub, self.settings, self._delay_map(),
                               profiles=self.ai_sticky.profiles(),
                               exitmap=self.ai_sticky.exitmap())

    # ══════════ 节点 / 模式 ══════════
    def select_node(self, name: str) -> bool:
        group = self.settings.get("main_group") or "节点选择"
        if self._purity_running or self._speed_running:
            self.notify("正在检测中，完成后再切换节点")
            return False
        # 「自动选择」这类 url-test 组会自己漂到失效节点上，
        # 手动点它时改成「测速 + 验证后落到具体节点」。
        if name in {"自动选择", "自动切换"}:
            self._bg_auto = threading.Thread(target=self.auto_pick_best, daemon=True)
            self._bg_auto.start()
            return True
        # 往 AI 档案组里切节点要先过粘性校验：锁的是哪个出口，就只能在这个
        # 出口的节点之间换。主组不受影响（档案有自己的组和端口）。
        allowed, why = self.ai_sticky.guard_select(name, group)
        if not allowed:
            self.notify(why)
            return False
        if why:
            log.info("粘性提示：%s", why)
        try:
            self.api.select(group, name)
        except ApiError as e:
            log.warning("切换节点失败: %s", e)
            self.notify(f"切换失败：{e}")
            return False
        sel = dict(self.settings.get("selected") or {})
        sel[group] = name
        self.settings["selected"] = sel
        self.settings.save()
        self._set(busy="")
        log.info("已切换到 %s", name)
        self.notify(f"当前节点：{name}")
        self.refresh_now()
        self._probe_selected(name)
        return True

    def _probe_selected(self, name: str) -> None:
        """切完节点顺手探一次出口 IP/城市，好让列表和卡片直接显示从哪出去。"""
        known = (self.state.get("purity") or {}).get(name) or {}
        if known.get("ip") and known.get("city"):
            return
        if not self.settings.get("probe_on_select", True):
            return

        def run():
            time.sleep(1.5)          # 等连接真正建起来
            if self._purity_running or self._speed_running:
                return
            try:
                self.check_purity([name], 0)
            except Exception as e:  # noqa: BLE001
                log.debug("切节点后探测出口失败: %s", e)

        threading.Thread(target=run, daemon=True).start()

    def _apply_saved_selection(self) -> None:
        group = self.settings.get("main_group") or "节点选择"
        try:
            proxies = self.api.proxies()
        except ApiError:
            return
        g = proxies.get(group, {})
        all_nodes = g.get("all") or []
        saved = (self.settings.get("selected") or {}).get(group)

        if saved and saved in all_nodes:
            try:
                self.api.select(group, saved)
                log.info("恢复上次节点: %s", saved)
            except ApiError as e:
                log.info("恢复节点失败: %s", e)
            return

        # 首次运行：挑一个具体节点先顶上，真正的可用性验证由 boot-verify 完成
        prefer = next(
            (n for n in all_nodes
             if n not in ("DIRECT", "REJECT", "PASS", "自动选择", "自动切换")),
            None,
        )
        if prefer:
            try:
                self.api.select(group, prefer)
                sel = dict(self.settings.get("selected") or {})
                sel[group] = prefer
                self.settings["selected"] = sel
                self.settings.save()
                log.info("默认节点: %s", prefer)
            except ApiError as e:
                log.info("设置默认节点失败: %s", e)

    def set_mode(self, mode: str) -> None:
        mode = mode if mode in {"rule", "global", "direct"} else "rule"
        try:
            self.api.set_mode(mode)
        except ApiError as e:
            self.notify(f"切换模式失败：{e}")
            return
        self.settings["mode"] = mode
        self.settings.save()
        self._set(mode=mode)
        self.notify({"rule": "规则分流", "global": "全局代理", "direct": "全部直连"}[mode])

    def _apply_mode(self, mode: str) -> None:
        try:
            self.api.set_mode(mode)
            self._set(mode=mode)
        except ApiError as e:
            log.info("应用模式失败: %s", e)

    # ══════════ 状态刷新 ══════════
    def refresh_now(self) -> None:
        if not self.kernel.running():
            self._set(kernel_ok=False)
            return
        try:
            proxies = self.api.proxies()
        except ApiError as e:
            log.debug("读取 proxies 失败: %s", e)
            self._set(kernel_ok=False)
            return

        group = self.settings.get("main_group") or "节点选择"
        g = proxies.get(group, {})
        all_nodes = list(g.get("all") or [])
        now = g.get("now") or ""

        traffic = dict(self.state["traffic"])
        conns = 0
        try:
            c = self.api.connections()
            up = int(c.get("uploadTotal") or 0)
            down = int(c.get("downloadTotal") or 0)
            conns = len(c.get("connections") or [])
            t = time.time()
            lu, ld, lt = self._last_conn
            if lt and t > lt:
                dt = t - lt
                traffic = {
                    "up": up,
                    "down": down,
                    "up_speed": max(0, int((up - lu) / dt)),
                    "down_speed": max(0, int((down - ld) / dt)),
                }
            else:
                traffic.update({"up": up, "down": down})
            self._last_conn = (up, down, t)
        except ApiError:
            pass

        # 注册表读取可能因策略限制/只读 HKCU 抛异常；它绝不能拖垮整块 state 更新，
        # 否则 UI 会永远停在「启动中」。
        try:
            sp = sysproxy.is_enabled_to(f"127.0.0.1:{self.settings.get('mixed_port')}")
        except Exception as e:  # noqa: BLE001
            log.debug("读取系统代理状态失败: %s", e)
            sp = bool(self.state.get("sysproxy"))

        with self._lock:
            self.state.update(
                kernel_ok=True,
                error="",
                group_all=all_nodes,
                group_now=now,
                proxies=proxies,
                traffic=traffic,
                connections=conns,
                sysproxy=sp,
            )
        self._changed()

    # ══════════ 测速 ══════════
    DELAY_TTL = 12 * 3600          # 半天前的延迟不再拿来充数

    def _load_delays(self) -> None:
        """启动时把上次的测速结果读回来。

        没有这一步时，只要程序重启过（或用户自己重启一次内核），面板上的
        延迟就全是空白，非得手动点一次测速才回来 —— 用户看到的是
        「刷新以后延迟全没了」。
        """
        try:
            raw = json.loads(DELAYS.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except Exception as e:  # noqa: BLE001
            log.warning("延迟缓存读不出来（%s），当作没有", e)
            return
        if not isinstance(raw, dict):
            return
        now = time.time()
        out: dict[str, int] = {}
        newest = 0.0
        for name, item in raw.items():
            if not isinstance(item, dict):
                continue
            ms = _int(item.get("ms"), 0, 1)
            ts = _num(item.get("ts"))
            if ms <= 0 or ts <= 0 or (now - ts) > self.DELAY_TTL:
                continue
            out[str(name)] = ms
            newest = max(newest, ts)
        if out:
            with self._lock:
                self.state["delays"] = out
                self._delays_ts = newest
            log.info("读回上次测速结果：%d 个节点", len(out))

    def _save_delays(self, delays: dict[str, int]) -> None:
        """整份覆盖写：只留这次真测出来的节点，没测到的不再冒充有效。"""
        ensure_dirs()
        now = time.time()
        data = {k: {"ms": int(v), "ts": now} for k, v in delays.items() if v}
        tmp = DELAYS.with_name(DELAYS.name + ".tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, DELAYS)
        except OSError as e:
            log.warning("延迟缓存写入失败: %s", e)

    def _node_names(self) -> list[str]:
        """真实节点名（不含策略组）。state 里没有 nodes —— 节点表是 webui 现场
        从 snapshot 的 group_all 过滤出来的，这里必须走同一条路，否则拿到空列表，
        进度条永远只有阶段文字、没有百分比。"""
        st = self.snapshot()
        proxies = st.get("proxies") or {}
        group_types = {"selector", "urltest", "fallback", "loadbalance"}
        out = []
        for n in st.get("group_all") or []:
            if str((proxies.get(n) or {}).get("type", "")).lower() in group_types:
                continue
            out.append(str(n))
        return out

    def _probe_many(self, names: list[str], url: str, timeout: int,
                    workers: int = 12) -> dict[str, int]:
        """并发测一组节点的延迟，每完成一个就更新一次进度。

        并发度取 12：28 个节点的实测耗时和内核一次性测整组差不多（1~3 秒），
        但界面能拿到「17 / 28 · 61%」这样的真实进度，不用假装在动。
        """
        out: dict[str, int] = {}
        total = len(names)
        if not total:
            return out
        done = 0
        with ThreadPoolExecutor(max_workers=min(workers, total),
                                thread_name_prefix="delay") as ex:
            futures = {ex.submit(self._probe_one, n, url, timeout): n for n in names}
            for fut in as_completed(futures):
                done += 1
                try:
                    d = fut.result()
                except Exception:  # noqa: BLE001
                    d = None
                if d:
                    out[futures[fut]] = int(d)
                self._set_progress("delay", done, total, f"测延迟 {done}/{total}")
                if done == total or done % 4 == 0:
                    self._changed()
        return out

    def _probe_one(self, name: str, url: str, timeout: int) -> int | None:
        """单节点延迟；任何失败都返回 None，绝不把异常抛进线程池。"""
        try:
            return self.api.delay(name, url, timeout)
        except ApiError:
            return None
        except Exception:  # noqa: BLE001
            log.debug("测延迟失败：%s", name, exc_info=True)
            return None

    def test_delays(self, group: str | None = None) -> dict[str, int]:
        group = group or (self.settings.get("main_group") or "节点选择")
        url = self.settings.get("delay_url", "https://www.gstatic.com/generate_204")
        timeout = int(self.settings.get("delay_timeout_ms", 5000))
        self._set(busy="测速中")
        names = self._node_names()
        delays: dict[str, int] = {}
        err = ""
        try:
            if names:
                # 逐个节点测：内核的 /group/{g}/delay 是一次性返回整组结果，
                # 中途没有任何可读的进度，界面上只能干转圈。这里自己开一个
                # 有上限的线程池，每完成一个节点就报一次进度，百分比是真的。
                self._set_progress("delay", 0, len(names), "刷新延迟…")
                delays = self._probe_many(names, url, timeout)
            else:
                # 还没有节点列表（刚启动、订阅没加载）：退回内核一次性测整组
                self._set_progress("delay", 0, 0, "刷新延迟…")
                delays = self.api.group_delay(group, url, timeout)
            if not delays:
                err = "内核没有返回任何延迟（节点全部超时或内核未就绪）"
        except ApiError as e:
            err = f"测速失败：{e}"
            log.warning("测速失败: %s", e)
        except Exception:  # noqa: BLE001
            err = "测速异常，详情见日志"
            log.exception("测速异常")
        finally:
            # busy 必须无条件清掉：一旦漏在这里，_wait_idle 会永远返回 False，
            # 之后所有「测纯净度 / 带宽测速」都会被静默跳过，面板上毫无提示。
            self._set_progress()
            if delays:
                with self._lock:
                    self.state["delays"] = delays
                    self.state["delay_error"] = ""
                    self._delays_ts = time.time()
                self._save_delays(delays)
            else:
                # 一次失败不能把面板上已有的延迟全擦掉 —— 机场整体超时（504
                # all proxies timeout）或内核刚重启都会走到这里，旧数字虽然过
                # 期，但比一片「无延迟数据」有用。留着旧值，只把原因记下来。
                with self._lock:
                    self.state["delay_error"] = err or "测速失败"
            self._set(busy="")
            self._changed()
        if delays:
            best = min(delays.items(), key=lambda kv: kv[1])
            log.info("测速完成 %d 个节点，最快 %s %dms", len(delays), best[0], best[1])
        else:
            log.warning("测速没拿到结果：%s（保留上次的 %d 条）",
                        err, len(self.state.get("delays") or {}))
        return delays

    def _recent_delays(self, max_age: float = 120.0) -> dict[str, int]:
        with self._lock:
            ts = getattr(self, "_delays_ts", 0.0)
            d = dict(self.state.get("delays") or {})
        return d if d and (time.time() - ts) <= max_age else {}

    # ══════════ IP 纯净度 / 带宽 ══════════
    def _probe_targets(self, names: list[str] | None = None, limit: int = 0,
                       include_dead: bool = False) -> list[str]:
        """挑出可以检测的节点（排除策略组、DIRECT、信息行）。

        include_dead=True 时连「测速没通过」的节点也一起测（用户要求全测时用）。
        """
        proxies = self.state.get("proxies") or {}
        delays = self.state.get("delays") or {}
        group_types = {"selector", "urltest", "fallback", "loadbalance"}
        pool = [
            n for n in (self.state.get("group_all") or [])
            if (proxies.get(n) or {}).get("type", "").lower() not in group_types
            and n not in ("DIRECT", "REJECT")
        ]
        if names:
            pool = [n for n in pool if n in names]
        elif include_dead:
            pool = sorted(pool, key=lambda n: (delays.get(n) is None, delays.get(n) or 99999))
        else:
            alive = [n for n in pool if delays.get(n)]
            pool = sorted(alive, key=lambda n: delays[n]) if alive else pool
        return pool[:limit] if limit and limit > 0 else pool

    def _wait_idle(self, self_task: str = "", timeout: float = 25.0) -> bool:
        """等检测类长任务（纯净度/测速）结束。

        判据必须是真实旗标，不能是 state["busy"]：那只是一句给人看的文案，
        任何任务收尾都会把它清空 —— 包括不是自己的。两个任务同时拿它当锁，
        就会双双判「现在没人占」然后一起切节点，测出来的出口 IP 记到错节点上。

        self_task 传自己的名字。调用方在进来之前已经把自己那个旗标置 True 了，
        不排掉就会自己等自己，一路等到超时，任务永远发不出去。
        """
        running = {"purity": self._purity_running, "speed": self._speed_running}
        running.pop(self_task, None)
        end = time.time() + timeout
        while time.time() < end:
            if self._stop.is_set():
                return False
            if not any(running.values()):
                return True
            # 期间别的任务可能刚好收尾，重新读一次，别拿进函数时的旧值死等
            running["purity"] = self._purity_running
            running["speed"] = self._speed_running
            running.pop(self_task, None)
            time.sleep(0.4)
        log.warning("等待空闲超时（纯净度=%s 测速=%s 自己=%s）",
                    self._purity_running, self._speed_running, self_task or "-")
        return False

    def check_purity(self, names: list[str] | None = None, limit: int = 0,
                     include_dead: bool = False) -> int:
        """逐个节点切换后查询出口 IP 画像，返回成功数量。

        必须串行：同一时刻只有一个节点生效，无法并发。
        """
        if not self._claim_task("_purity_running"):
            self.notify("已有检测任务在跑")
            return 0
        if not self.kernel.running():
            self._purity_running = False
            self.notify("内核未运行，无法检测")
            return 0

        targets = self._probe_targets(names, limit, include_dead)
        if not targets:
            self._purity_running = False
            self.notify("没有可检测的节点")
            return 0

        if not self._wait_idle("purity"):
            self._purity_running = False
            self.notify("当前有任务在运行，稍后再试")
            return 0

        group = self.settings.get("main_group") or "节点选择"
        origin = self.state.get("group_now") or ""
        port = _int(self.settings.get("mixed_port"), 7891, 1024, 65535)
        ok = 0
        fail = 0
        total = len(targets)
        log.info("开始纯净度检测：%d 个节点", total)
        try:
            for i, name in enumerate(targets, 1):
                if self._stop.is_set():
                    log.info("检测被中断（程序要退出）")
                    break
                self._set(busy=f"纯净度 {i}/{total}")
                self._set_progress("purity", i, total, f"检测 {i}/{total} · {name}")
                # 单个节点出任何问题都不能拖垮整轮
                try:
                    self.api.select(group, name)
                    # 切完立刻打会碰上「新节点还在建连」；连续切换时前一个节点的
                    # 连接也还没拆干净，实测留 1.2s 成功率明显更高
                    time.sleep(1.2)
                    info = purity.fetch_exit_info(port, timeout=8.0)
                    if not info:
                        # 再给一次机会：有些落地节点首包慢，重试基本能拿到
                        time.sleep(2.5)
                        info = purity.fetch_exit_info(port, timeout=9.0)
                    if not info:
                        fail += 1
                        log.info("检测 %d/%d %s 查询失败（可能不通）", i, total, name)
                        continue
                    sc = purity.score(info, name)
                    purity.put(name, sc)
                    with self._lock:
                        self.state["purity"][name] = sc
                    ok += 1
                    log.info("检测 %d/%d %s -> %s %s 分", i, total, name,
                             str((sc or {}).get("ip") or ""), (sc or {}).get("score"))
                except Exception as e:  # noqa: BLE001
                    fail += 1
                    log.exception("检测 %d/%d %s 出错: %s: %s", i, total, name, type(e).__name__, e)
                    continue
                self._changed()
        except Exception as e:  # noqa: BLE001
            log.exception("纯净度检测循环异常终止: %s", e)
        finally:
            self._set_progress()
            if origin:
                try:
                    self.api.select(group, origin)
                except ApiError as e:
                    log.warning("任务结束还原节点 %s 失败: %s", origin, e)
            self._purity_running = False
            self._set(busy="")
            self.refresh_now()
        log.info("纯净度检测完成：%d 成功 / %d 失败", ok, fail)
        if ok:
            self.notify(f"纯净度检测完成（{ok} 个节点）")
        elif fail:
            self.notify("检测失败：节点连不通，先测速或换个节点")
        return ok

    def check_speed(self, names: list[str] | None = None, limit: int = 10) -> int:
        """下载测速（默认延迟最好的 10 个节点，每个 5MB）。"""
        if not self._claim_task("_speed_running"):
            self.notify("已有检测任务在跑")
            return 0
        if not self.kernel.running():
            self._speed_running = False
            self.notify("内核未运行，无法测速")
            return 0

        targets = self._probe_targets(names, limit)
        if not targets:
            self._speed_running = False
            self.notify("没有可测速的节点")
            return 0

        if not self._wait_idle("speed"):
            self._speed_running = False
            self.notify("当前有任务在运行，稍后再试")
            return 0

        group = self.settings.get("main_group") or "节点选择"
        origin = self.state.get("group_now") or ""
        port = _int(self.settings.get("mixed_port"), 7891, 1024, 65535)
        ok = 0
        total = len(targets)
        log.info("开始带宽测速：%d 个节点", total)
        try:
            for i, name in enumerate(targets, 1):
                if self._stop.is_set():
                    break
                self._set(busy=f"测速 {i}/{total}")
                self._set_progress("speed", i, total, f"测速 {i}/{total} · {name}")
                try:
                    self.api.select(group, name)
                except ApiError:
                    continue
                time.sleep(0.18)
                res = purity.measure_speed(port, timeout=20.0)
                if not res:
                    continue
                with self._lock:
                    self.state["speed"][name] = res
                ok += 1
                self._changed()
        finally:
            self._set_progress()
            if origin:
                try:
                    self.api.select(group, origin)
                except ApiError as e:
                    log.warning("任务结束还原节点 %s 失败: %s", origin, e)
            self._speed_running = False
            self._set(busy="")
            self.refresh_now()
        log.info("带宽测速完成：%d/%d 成功", ok, len(targets))
        if ok:
            self.notify(f"测速完成（{ok} 个节点）")
        return ok

    def auto_pick_best(self) -> str | None:
        """测速 → 按延迟排序 → 逐个做真实 HTTP 验证 → 选中第一个真能上网的节点。

        只测速是不够的：机场节点经常「延迟好看但 TCP/TLS 握不上」，
        直接用会表现为「自动选择」一会儿能上一会儿上不了。
        """
        group = self.settings.get("main_group") or "节点选择"
        delays = self._recent_delays() or self.test_delays(group) or (self.state.get("delays") or {})
        allowed = set(self.state.get("group_all") or [])
        proxies = self.state.get("proxies") or {}
        group_types = {"selector", "urltest", "fallback", "loadbalance"}
        cand = sorted(
            (k for k, v in delays.items()
             if k in allowed and v and v > 0
             and (proxies.get(k, {}).get("type", "").lower() not in group_types)),
            key=lambda k: delays[k],
        )[:8]
        if not cand:
            return None
        before = self.state.get("group_now")   # 验证过程里 group_now 会被改写，先留底
        self._set(busy="验证节点")
        try:
            best = self._verify_and_select(cand)
        finally:
            self._set(busy="")
        if best:
            log.info("已选中可用节点: %s", best)
            if best != before:
                self.notify(f"已切换到可用节点：{best}")
        return best

    def _verify_and_select(self, candidates: list[str], timeout: float = 3.5) -> str | None:
        """逐个验证候选节点：连发两次真实请求都成功才算可用。

        机场节点会「刚测通 2 秒后就掉」，单次验证选出来的节点经常立刻不可用。
        但超时不能给太长：每试一个节点都要先 select（断流一次），
        8 个候选 × 6 秒 = 用户在 48 秒里被断 8 次，比不切还糟。
        """
        group = self.settings.get("main_group") or "节点选择"
        for name in candidates:
            try:
                self.api.select(group, name)
            except ApiError as e:
                log.debug("选择 %s 失败: %s", name, e)
                continue
            time.sleep(0.25)
            ok1, why1 = self._probe_detail(timeout)
            if not ok1:
                # 带上失败原因：只写「首次验证失败」时，事后完全分不清是
                # 节点 RST、TLS 被打断，还是本机代理端口没人听。
                log.info("节点 %s 首次验证失败: %s", name, why1)
                continue
            time.sleep(0.6)
            ok2, why2 = self._probe_detail(timeout)
            if not ok2:
                log.info("节点 %s 二次验证失败（抖动）: %s", name, why2)
                continue
            sel = dict(self.settings.get("selected") or {})
            sel[group] = name
            self.settings["selected"] = sel
            self.settings.save()
            self._set(group_now=name)
            return name
        return None

    def _probe_via_proxy(self, timeout: float = 6.0) -> bool:
        """通过本地代理端口做一次真实 HTTPS 请求，确认整条链路可用。"""
        return self._probe_detail(timeout)[0]

    def _probe_detail(self, timeout: float = 6.0) -> tuple[bool, str]:
        """同上，但把失败原因带出来 —— 排查「节点到底怎么挂的」全靠这个。"""
        port = _int(self.settings.get("mixed_port"), 7891, 1024, 65535)
        p = f"http://127.0.0.1:{port}"
        s = requests.Session()
        s.trust_env = False
        s.proxies = {"http": p, "https": p}
        # 两个站点的失败原因都留着：以前只报最后一个，gstatic 被 reset、
        # cloudflare 超时，日志里永远只看得到 cp.cloudflare.com，
        # 判断「到底是节点挂了还是本机在拦」时白丢一半证据。
        reasons: list[str] = []
        try:
            for url in ("https://www.gstatic.com/generate_204",
                        "https://cp.cloudflare.com/generate_204"):
                host = url.split("/")[2]
                try:
                    r = s.get(url, timeout=timeout, allow_redirects=False)
                    if r.status_code in (200, 204):
                        return True, ""
                    reasons.append(f"{host} HTTP {r.status_code}")
                except requests.Timeout:
                    reasons.append(f"{host} 超时 {timeout:g}s")
                except requests.ConnectionError as e:
                    # 代理端口本身连不上，说明内核没了；连上了被 reset 才是节点的问题
                    tail = str(e)[-90:]
                    reasons.append(f"{host} 连接失败（{tail}）")
                except Exception as e:  # noqa: BLE001
                    reasons.append(f"{host} {type(e).__name__}: {str(e)[-60:]}")
            return False, " | ".join(reasons) or "无响应"
        finally:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass

    def ensure_usable(self) -> str | None:
        """当前节点还活着就什么都不做，挂了才重新挑。"""
        if not self.kernel.running():
            return None
        if self._probe_via_proxy(4.0):
            return self.state.get("group_now")
        log.warning("当前节点不可用，开始重新选择")
        return self.auto_pick_best()

    def _probe_ai(self, timeout: float = 8.0) -> tuple[bool, str]:
        """单独确认 AI 专用通道能不能出去。

        codex / claude 走的是 AI_GROUP，跟主节点不是同一条线 ——
        主节点好好的、AI 节点挂了，用户看到的就是「codex 连不上但别的都正常」。
        所以这条必须自己测，不能靠主节点的探测结果推断。
        """
        if not self.settings.get("ai_enabled", True):
            return True, ""
        port = _int(self.settings.get("mixed_port"), 7891, 1024, 65535)
        p = f"http://127.0.0.1:{port}"
        s = requests.Session()
        s.trust_env = False
        s.proxies = {"http": p, "https": p}
        try:
            # 用 AI 客户端真正会连的接口当探针。官网首页（www.anthropic.com）
            # 走的是另一套 Cloudflare 策略，探测结果跟 api 不一样，别拿它当判据。
            for url in ("https://api.openai.com/v1/models",
                        "https://api.anthropic.com/v1/models"):
                host = url.split("/")[2]
                try:
                    r = s.get(url, timeout=timeout, allow_redirects=False)
                    # 401 = 没给 key，这说明隧道和国家都没问题。
                    # 但 403 得看正文：unsupported_country 是「这个出口地区
                    # 不在服务范围」，跟链路好坏无关 —— 澳门节点就是这种，
                    # 延迟最低、TCP 全通，Codex 却直接连不上。
                    if r.status_code == 403:
                        body = ""
                        try:
                            body = (r.text or "")[:600]
                        except Exception:  # noqa: BLE001
                            body = ""
                        low = body.lower()
                        if ("unsupported_country" in low or "not supported" in low
                                or "unsupported" in low and "country" in low):
                            return False, f"{host} 出口地区不受支持（OpenAI 拒绝该地区）"
                        return False, f"{host} HTTP 403（被拦）"
                    if r.status_code < 500:
                        return True, ""
                    return False, f"{host} HTTP {r.status_code}"
                except requests.exceptions.SSLError:
                    # 握手阶段就被对端重置：不是节点挂了，是这个出口地区被拒
                    return False, f"{host} TLS 被重置（出口地区被拒）"
                except requests.Timeout:
                    return False, f"{host} 超时 {timeout:g}s"
                except requests.ConnectionError as e:
                    tail = str(e)[-90:]
                    low = tail.lower()
                    if "eof" in low or "reset" in low or "aborted" in low:
                        return False, f"{host} 连接被中断（出口地区可能被拒）"
                    return False, f"{host} 连接失败（{tail}）"
                except Exception as e:  # noqa: BLE001
                    return False, f"{host} {type(e).__name__}"
            return False, "无响应"
        finally:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass

    AI_PROBE_URL = "https://api.openai.com/v1/models"

    def ai_ranking(self, limit: int = 6) -> list[tuple[int, str]]:
        """让内核自己并发测一遍 AI 组里每个成员到 api.openai.com 的真实延迟。

        为什么不能靠「地区顺序 + 通用测速」挑：机场把不同服务放在同一台落地
        机器的不同端口上，可达性完全不一样（实测 20179 整片 i/o timeout，
        20138 通），而且哪个端口通还要看用户当前这条链路（手机热点 + 4G 尤其
        明显）。只有在用户自己机器上、对着目标域名实测才作数。
        返回 [(毫秒, 节点名)]，按快慢排，只含真能过的；limit<=0 表示全都要。
        """
        out: list[tuple[int, str]] = []
        try:
            delays = self.api.group_delay(configgen.AI_GROUP, self.AI_PROBE_URL, 6000)
        except Exception as e:  # noqa: BLE001
            log.debug("AI 组实测失败: %s", e)
            return out
        for name, ms in (delays or {}).items():
            try:
                val = int(ms)
            except (TypeError, ValueError):
                continue
            if val > 0:
                out.append((val, str(name)))
        # 「能连上」不等于「能用」：澳门这种地区 TCP、TLS 全通，
        # 延迟还最低，但 OpenAI 直接回 unsupported_country。
        # 所以先按地区名单剔掉，再按延迟排。
        out = [(ms, n) for ms, n in out
               if not hotspot.is_blocked_region(n, self.settings)]
        out.sort()
        if out:
            log.info("AI 组实测：%d 个能过 api.openai.com，最快 %dms %s",
                     len(out), out[0][0], out[0][1])
        else:
            log.warning("AI 组实测：没有一个成员能过 api.openai.com")
        return out[:limit] if limit and limit > 0 else out

    def _heal_ai(self) -> None:
        """AI 节点挂了就在 AI 组里换一个**实测能通**的，别去动主节点。"""
        if self.settings.get("ai_pin"):
            # 用户锁死了节点：宁可探测报错也不换。换节点会换出口 IP，
            # 对已登录的 AI 账号是实打实的风险（风控重新过一遍）。
            log.debug("AI 节点已锁定（%s），跳过自愈切换", self.settings.get("ai_node") or "")
            return
        proxies = self.state.get("proxies") or {}
        g = proxies.get(configgen.AI_GROUP) or {}
        cur = str(g.get("now") or "")
        delays = self.state.get("delays") or {}
        raw = [str(m) for m in (g.get("all") or [])
               if m and str(m) != cur and str(m) != configgen.AI_GROUP]
        if not raw:
            # 组里只有一个成员时这句每 2 分钟来一次，纯粹是噪声：说一遍就够，
            # 而且要说清能做什么，不只是陈述「没有可切的」。
            if not getattr(self, "_ai_heal_said", False):
                self._ai_heal_said = True
                log.warning("AI 组里只有当前这一个节点，没有可换的：给 AI 组多加几个节点，或在「分流 → AI」里换一个不在封锁名单的地区")
            else:
                log.debug("AI 组里没有其它可切节点")
        # 先用实测结果：能过 api.openai.com 的按快慢排，前面几个才值得断流去试
        measured = [n for _ms, n in self.ai_ranking(limit=0)
                    if n != cur and n != configgen.AI_GROUP]
        if measured:
            cand = measured
            log.info("按实测结果依次试：%s", " / ".join(measured[:4]))
        else:
            # 实测拿不到（内核不支持组测速 / 全都不通）才退回地区排序
            # 先按地区筛：切到被 OpenAI 拒绝的地区也是白断一次流
            cand = [m for m in raw if not hotspot.is_blocked_region(m, self.settings)]
            if not cand:
                log.warning("AI 组里没有非封锁地区节点，只能在封锁地区里碰运气")
                cand = raw
            cand.sort(key=lambda k: (hotspot.region_rank(k, self.settings),
                                     delays.get(k) or 99999))
        # 候选少试几个：每试一个都要断流一次
        for name in cand[:4]:
            try:
                self.api.select(configgen.AI_GROUP, name)
            except ApiError as e:
                log.debug("AI 切 %s 失败: %s", name, e)
                continue
            time.sleep(0.3)
            ok, why = self._probe_ai(7.0)
            if ok:
                self.settings["ai_node"] = name
                self.settings.save()
                log.info("AI 通道已切到 %s", name)
                self.notify(f"AI 通道已切换：{name}")
                return
            log.info("AI 候选 %s 也不通：%s", name, why)
        log.warning("AI 组里没找到能用的节点（实测也全不通：机场落地/端口在你这条链路上整片失效）")

    # ══════════ 系统代理 / 自启 ══════════
    def toggle_system_proxy(self, on: bool, silent: bool = False) -> None:
        server = f"127.0.0.1:{self.settings.get('mixed_port')}"
        if on and not silent:
            # 手动点开关时也拦一道：校园网没过认证就接管，
            # 用户会立刻打不开任何网页，连认证页都进不去 —— 这比「点了没反应」糟得多
            blocked, why = netguard.portal_status()
            if blocked:
                hint = ("现在多半还没登录校园网。先把登录页打开、登录成功，"
                        "再回来开这个开关（程序也会自动接上）") if why == "captive" else \
                       "现在网络还没通。等能正常打开网页了再开这个开关（程序也会自动接上）"
                log.warning("拒绝接管系统代理：%s", why)
                self.notify(hint)
                self._set(sysproxy=False, sysproxy_hold=True)
                return
        # 先把意图落盘再动注册表：顺序反了的话，注册表改完、save 抛异常，
        # settings 里还是旧值，退出时按旧值判断就漏还原 → 用户断网。
        prev = bool(self.settings.get("system_proxy", False))
        self.settings["system_proxy"] = bool(on)
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            self.settings["system_proxy"] = prev
            log.warning("保存系统代理开关失败: %s", e)
            self.notify(f"保存设置失败：{e}")
            return
        try:
            if on:
                sysproxy.enable(server)
            else:
                sysproxy.disable()
        except Exception as e:  # noqa: BLE001
            # 注册表没改成功：把 settings 回滚，保持两边一致
            self.settings["system_proxy"] = prev
            try:
                self.settings.save()
            except Exception:  # noqa: BLE001
                pass
            log.warning("系统代理操作失败: %s", e)
            self.notify(f"系统代理操作失败：{e}")
            return
        self._set(sysproxy=bool(on), sysproxy_hold=False)
        if not silent:
            self.notify("系统代理已开启" if on else "系统代理已关闭（浏览器等不再走代理）")

    def set_autostart(self, on: bool) -> None:
        try:
            real = autostart.toggle(bool(on))
        except Exception as e:  # noqa: BLE001
            self.notify(f"设置开机自启失败：{e}")
            return
        self.settings["autostart"] = real
        self.settings.save()
        self._set(autostart=real)
        self.notify("已设置开机自启" if real else "已取消开机自启")

    # ══════════ 杂项 ══════════
    def open_dashboard(self) -> None:
        base = f"http://127.0.0.1:{self.settings['controller_port']}"
        url = f"{base}/ui/" if (UI_DIR / "index.html").exists() else base
        webbrowser.open(url)

    def open_log(self) -> None:
        import os

        os.startfile(str(LOGS))  # noqa: S606

    def close_connections(self) -> None:
        try:
            self.api.close_all_connections()
            self.notify("已断开全部连接")
        except ApiError as e:
            self.notify(f"操作失败：{e}")

    def restart_kernel(self) -> bool:
        """重启内核；返回「端口真的起来了」才为 True。

        为什么必须返回 bool：set_tun() 里写的是 ok = restart_kernel()，旧实现返回
        None，恒为假，于是每次切 TUN 都被判成失败并回滚，TUN 永远开不起来。AI 接口
        和 netdoctor 也按布尔读这个结果。
        并发：抢不到总锁说明别的任务正在改内核，直接返回 False（≠ 失败，调用方按
        「跳过」处理即可），绝不排队等着互相踩。
        """
        if not self._work_try():
            # 「跳过」和「失败」都返回 False（set_tun 需要布尔），但调用方要能区分：
            # 托盘据此提示「有其它任务在操作内核」而不是误报「重启失败」。
            log.info("内核正被其它任务操作（重启/体检/测速），本次重建跳过")
            self._set(kernel_skip=True)
            return False
        self._set(kernel_skip=False)
        with self._lock:
            prev_busy = self.state.get("busy") or ""
        self._set(busy="重启内核")
        ok = False
        err = ""
        try:
            self.kernel.stop()
            ok = bool(self.kernel.start())
            if not ok:
                err = self.kernel.last_error or ""
        except Exception as e:  # noqa: BLE001
            log.exception("重启内核异常")
            err = f"重启内核失败：{e}"
        finally:
            # busy 漏清会让所有后续任务被 _wait_idle 永久挡住；恢复成进来时的文案，
            # 免得把外层任务（比如「切换 TUN」）的标题抹掉
            self._set(busy=prev_busy, kernel_ok=ok, error=err)
            self._work_done()
        if ok:
            try:
                self._apply_saved_selection()
            except Exception as e:  # noqa: BLE001
                log.warning("恢复节点选择失败: %s", e)
            # 新内核里没有任何 select 的钉选状态：场景组/AI 组会退回组内第一个成员。
            # start() 里走的是同样两步，重启后必须补一遍，否则用户钉住的节点在内核
            # 一重启就「自己跑了」。
            for fn, what in ((self._sync_ai_node, "AI 节点"), (self._sync_scene_nodes, "场景节点")):
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    log.warning("重启后同步%s失败: %s", what, e)
        self.refresh_now()
        return ok

    # ══════════ 后台线程 ══════════
    def _start_loops(self) -> None:
        if self._loops_started:
            return
        self._loops_started = True
        self._spawn("refresh", self._loop_refresh)
        if int(self.settings.get("delay_interval_min", 20)) > 0:
            self._spawn("delay", self._loop_delay)
        self._spawn("health", self._loop_health)
        self._spawn("heal", self._loop_heal)
        if int(self.settings.get("sub_update_hours", 6)) > 0:
            self._spawn("sub", self._loop_sub)
        self._spawn("sub-pool", self._loop_sub_pool)
        self._spawn("boot-verify", self._boot_verify)
        if self.settings.get("auto_update", True):
            self._spawn("update", self._loop_update)

    def _loop_health(self) -> None:
        """每 20 秒做一次系统代理看护 + 每 45 秒轻量探测节点。

        节拍在这里，具体动作在 _tick_net/_tick_sysproxy/_tick_ai/_tick_probe：
        一轮的固定顺序是 ⓪ 网络变化 → ① 系统代理 → ②-a AI → ② 节点。
        """
        tick = 0
        while not self._stop.wait(20):
            tick += 1
            self._tick_net(tick)
            if self._tick_sysproxy():
                # 校园网还没认证：这一轮谁都别碰，等下一轮再说
                continue
            self._tick_ai(tick)
            self._tick_probe(tick)
            self._tick_sticky(tick)

    def _tick_net(self, tick: int) -> None:
        """⓪ 网络换了（热点重连 / 切 WiFi / 换 SIM 卡）就重建内核。

        iPhone 热点每次重连本地 IP 都会变（.2 ~ .14），旧内核还绑在
        上一个地址上，表现就是「看着连着但什么都没速度」。
        """
        if not (tick % 3 == 0 and self.settings.get("net_change_restart", True)
                and self.kernel.running()):
            return
        try:
            nid = tuple(hotspot.net_id())
        except Exception:  # noqa: BLE001
            nid = ()
        prev = getattr(self, "_net_id", ())
        if nid and prev and nid != prev:
            # 热点/校园网会在两个地址之间来回横跳，旧逻辑一看到不同就
            # 重建内核，跳一次断流几秒，用户感觉就是「网络忽好忽坏」。
            # 现在要连续两轮采样都指向同一个新地址才重建，并且距上次
            # 重建不足 2 分钟就先忍一轮。
            stable = nid == getattr(self, "_net_pending", ())
            self._net_pending = nid
            since = time.time() - float(getattr(self, "_net_restart_at", 0.0))
            if not stable:
                log.info("网络地址 %s → %s，先等下一轮确认", prev, nid)
            elif since < 120:
                log.info("网络地址仍在变（%s），距上次重建仅 %.0fs，暂不重建", nid, since)
            elif not self._work_try():
                # 非阻塞：内核正被体检/测速/切 TUN 占着就等下一轮，
                # 也不能先把 _net_restart_at 更新掉，否则要白等 2 分钟
                log.info("内核正忙，网络变化后的重建推迟到下一轮")
            else:
                log.warning("网络变化 %s → %s（连续两轮稳定），重建内核", prev, nid)
                try:
                    self._net_id = nid
                    self._net_restart_at = time.time()
                    self._ai_fail = 0
                    if self.restart_kernel():
                        self.notify("网络已切换，内核已重建")
                    else:
                        log.warning("网络切换后重建内核失败：%s",
                                    self.state.get("error") or "未知原因")
                except Exception as e:  # noqa: BLE001
                    log.warning("网络切换后重建内核失败: %s", e)
                finally:
                    self._work_done()
        elif nid:
            self._net_id = nid
            self._net_pending = nid

    def _tick_sysproxy(self) -> bool:
        """① 系统代理看护：别的代理客户端会偷偷把注册表改回去。

        返回 True 表示「这一轮网络还没就绪、外层应直接跳过后续探测」
        （原实现用 continue 表达，拆分后必须原样保留这个短路）。
        """
        if not (self.settings.get("system_proxy") and self.kernel.running()):
            return False
        server = f"127.0.0.1:{self.settings['mixed_port']}"
        if sysproxy.is_enabled_to(server):
            return False
        # 抢回来之前必须先确认「现在接管是帮忙而不是添乱」。
        # 校园网没认证时，代理被清掉恰恰是用户自己修的（或火绒修的），
        # 我们每 20 秒抢一次，用户就永远进不了认证页。
        blocked, why = netguard.portal_status()
        if blocked:
            if not self.state.get("sysproxy_hold"):
                log.info("网络尚未就绪（%s），暂不接管系统代理", why)
                self._set(sysproxy_hold=True, sysproxy=False)
            return True
        if self.state.get("sysproxy_hold"):
            self._set(sysproxy_hold=False)
        log.warning("系统代理被其它程序改动，重新接管回 %s", server)
        try:
            sysproxy.enable(server)
            self._set(sysproxy=True)
        except Exception as e:  # noqa: BLE001
            log.warning("重新接管系统代理失败: %s", e)
        return False

    def _tick_ai(self, tick: int) -> None:
        """②-a AI 通道单独看护（每 3 轮 = 60 秒）。

        主节点正常不代表 AI 那条线正常，而 codex/claude 只走 AI 那条线 ——
        只测主节点会让「AI 挂了」完全隐形。注意：self.state 里没有 "ai" 这个
        键（前端那份是 build_state 现算的），判据必须读 settings，否则这个
        分支永远不会进。连续 2 次失败才自愈，避免一次抖动就换节点。
        """
        if not (tick % 3 == 0 and self.settings.get("ai_enabled", True)
                and self.kernel.running()):
            return
        # 用总锁而不是 state["busy"]：busy 只是个文案串，任何任务收尾都会清空它，
        # 于是「测速进行中」这里照样会往下跑，和测速抢同一个出口。
        if not self._work_try():
            return
        try:
            ok_ai, why_ai = self._probe_ai(8.0)
            if ok_ai:
                if getattr(self, "_ai_fail", 0):
                    log.info("AI 通道恢复正常（之前连续失败 %d 次）", self._ai_fail)
                self._ai_fail = 0
                self._ai_heal_at = 0.0
                self._ai_heal_said = False
                return
            # 计数只累加，不在自愈时清零：清零会让日志永远停在「连续 1 次 /
            # 连续 2 次」之间来回跳，看不出到底坏了多久。
            self._ai_fail = getattr(self, "_ai_fail", 0) + 1
            n = self._ai_fail
            # 出口地区被拒这种事不会自己好，一分钟一条 WARNING 只会把真正有用的
            # 几行挤掉（用户导出的日志里九成是这句）。前两次说清楚，之后每 10 次
            # 提醒一次，其余进 debug 让日志只留结论。
            if n <= 2 or n % 10 == 0:
                log.warning("AI 通道探测失败（连续 %d 次）：%s", n, why_ai)
            else:
                log.debug("AI 通道探测失败（连续 %d 次）：%s", n, why_ai)
            if n < 2:
                return
            now = time.time()
            if now < getattr(self, "_ai_heal_at", 0.0):
                return      # 自愈要断流切节点，10 分钟内不重复折腾同一条线
            self._ai_heal_at = now + 600.0
            try:
                self._heal_ai()
            except Exception as e:  # noqa: BLE001
                log.warning("AI 通道自愈失败: %s", e)
        finally:
            # finally 保证探测抛异常也会放开锁，否则后面所有任务永久跳过
            self._work_done()

    def _tick_sticky(self, tick: int) -> None:
        """AI 档案的出口漂移检测 + 服务探针。

        周期由 ai_probe_interval 决定（默认 600s），这里每 20 秒问一次、由
        AiSticky 自己判到没到点 —— 这样改了设置立刻生效，不用重启。
        必须在 _work_try 保护下跑：trace 要走代理端口，而画像重建期间任何
        请求打在"半切换"窗口上都会得出错误结论（上次 55 个节点全假失败）。
        """
        if self._stop.is_set() or not self.kernel.running():
            return
        if not self.settings.get("ai_sticky", True):
            return
        if not self.ai_sticky.profiles():
            return
        if not self._work_try():
            return
        try:
            out = self.ai_sticky.tick()
            if out.get("drifts"):
                with self._lock:
                    self.state["ai_drift"] = out["drifts"]
                    self.state["ai_drift_at"] = int(time.time())
        except Exception as e:  # noqa: BLE001
            log.warning("AI 档案巡检失败: %s", e)
        finally:
            self._work_done()

    def _tick_probe(self, tick: int) -> None:
        """② 节点健康探测（每 2 轮 = 40 秒）。

        机场节点抖 30–60 秒很正常。2 次（约 80 秒）就换节点太急，
        换节点本身要断流几秒，一到两次重选叠加起来，用户会以为「整个软件坏了」，
        所以连续 3 次失败才自动换节点。
        """
        if tick % 2 or not self.settings.get("heal", True) or not self.kernel.running():
            return
        if self._stop.is_set():
            return  # 正在退出，别干扰
        # 正在测速/切换/体检（持有总锁）时不要探测：这时候的失败是别人的操作造成的，
        # 连续 3 次就会误触发「自动换节点」。
        if not self._work_try():
            return
        try:
            ok, why = self._probe_detail(4.0)
            if ok:
                if self._health_fail:
                    log.info("节点恢复正常（之前连续失败 %d 次）", self._health_fail)
                self._health_fail = 0
                return
            self._health_fail = getattr(self, "_health_fail", 0) + 1
            log.warning("健康探测失败（连续 %d 次）：%s", self._health_fail, why)
            if self._health_fail < 3:
                return
            self._health_fail = 0
            try:
                picked = self.ensure_usable()
                if picked:
                    self.notify(f"节点已自动切换：{picked}")
            except Exception as e:  # noqa: BLE001
                log.warning("自动切换失败: %s", e)
        finally:
            self._work_done()


    def _boot_verify(self) -> None:
        """启动后确认当前节点真能上网；不行就自动换个能用的。"""
        if self._stop.wait(2):
            return
        try:
            if self.settings.get("auto_best"):
                self.auto_pick_best()
            else:
                self.ensure_usable()
            self.refresh_now()
        except Exception as e:  # noqa: BLE001
            log.warning("启动自检异常: %s", e)

    def _spawn(self, name: str, fn) -> None:
        # 这个列表只在 shutdown 时 join 用；跑完的及时摘掉，否则像 GitHub 自检
        # 这种「点一次起一个」的任务会让列表无限涨。
        self._threads = [t for t in self._threads if t.is_alive()]
        t = threading.Thread(target=fn, name=f"loop-{name}", daemon=True)
        t.start()
        self._threads.append(t)

    def _loop_refresh(self) -> None:
        while not self._stop.wait(2.0):
            try:
                self.refresh_now()
            except Exception as e:  # noqa: BLE001
                log.debug("刷新异常: %s", e)

    def _loop_delay(self) -> None:
        interval = max(1, int(self.settings.get("delay_interval_min", 20))) * 60
        while not self._stop.wait(8):
            try:
                self.test_delays()
            except Exception as e:  # noqa: BLE001
                log.debug("测速异常: %s", e)
            if self._stop.wait(interval):
                return

    def _loop_heal(self) -> None:
        """健康看护：auto_best 开就追最快，否则只在当前节点失效时换。"""
        interval = max(1, int(self.settings.get("auto_best_interval_min", 30))) * 60
        while not self._stop.wait(interval):
            try:
                if self.settings.get("auto_best"):
                    self.auto_pick_best()
                elif self.settings.get("heal", True):
                    self.ensure_usable()
            except Exception as e:  # noqa: BLE001
                log.debug("健康看护异常: %s", e)

    def _loop_sub(self) -> None:
        interval = max(1, int(self.settings.get("sub_update_hours", 6))) * 3600
        while not self._stop.wait(interval):
            try:
                self.update_subscription()
            except Exception as e:  # noqa: BLE001
                log.debug("订阅更新异常: %s", e)

    def _loop_sub_pool(self) -> None:
        """合并模式看门狗：启动后先查一次，之后每 3 分钟刷余额 + 看要不要换账号。"""
        wait = 18
        while not self._stop.wait(wait):
            wait = 180
            if self.sub_mode() != "merge":
                continue
            try:
                self.refresh_sub_infos()
            except Exception as e:  # noqa: BLE001
                log.debug("刷新订阅余额异常: %s", e)
            try:
                self.check_sub_health()
            except Exception as e:  # noqa: BLE001
                log.debug("合并模式巡检异常: %s", e)

    # ══════════ 自动更新 ══════════
    # ── 代理冲突清理 ───────────────────────────────────────────────────
    def _self_pids(self) -> set[int]:
        """自己的进程集合（含内核及其子进程），扫描时排除 —— 否则一键清理会把自己杀掉。

        为什么要连子孙一起算：内核是独立的子进程，被杀软/代理链再拉起的孙进程
        （比如它的 DNS 辅助进程）同样属于「自己」，只记内核那一个 pid 会把这些
        当成「别的代理客户端」，一键清理就打到自己的腿上。
        为什么不再无条件加 os.getppid()：从资源管理器/终端启动时父进程是
        explorer.exe 或 cmd.exe，把父进程排除掉，正好漏掉「父进程真是那个冲突
        代理」的情况；只有父进程确实是同一个可执行文件（PyInstaller 的 bootloader
        以同名父进程方式存在）时才算自己，判据由 _same_exe_ancestors 给出。
        """
        pids = {os.getpid()}
        pid = getattr(getattr(self.kernel, "proc", None), "pid", None)
        if pid:
            try:
                pids.add(int(pid))
            except (TypeError, ValueError):
                pass
        pids |= self._descendants(pids)
        # 同名父进程（打包器的 bootloader）也算自己：漏掉它，白名单/防火墙规则
        # 只覆盖子进程，等于给自己留了个「绕过自己规则」的口子
        pids |= self._same_exe_ancestors({os.getpid()})
        return pids

    @staticmethod
    def _proc_pairs() -> list[tuple[int, int, str]]:
        """进程快照：(pid, 父 pid, exe 名)。非 Windows 或失败一律空列表。

        纯 ctypes + 只读快照，不引入第三方依赖；失败也不能影响代理冲突扫描（那
        只是辅助功能），所以整段 try/except 兜住。exe 名用来判断「这个祖先是不是
        同一个可执行文件」—— PyInstaller 的 bootloader 就是同名父进程。
        """
        if os.name != "nt":
            return []
        try:
            import ctypes
            from ctypes import wintypes

            class _PROCESSENTRY32(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                    ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_char * 260),
                ]

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
            k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
            k32.Process32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32)]
            k32.Process32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32)]
            k32.CloseHandle.argtypes = [wintypes.HANDLE]

            # TH32CS_SNAPPROCESS = 0x2
            snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
            if not snap or snap == wintypes.HANDLE(-1).value:
                return []
            pairs: list[tuple[int, int, str]] = []
            try:
                ent = _PROCESSENTRY32()
                ent.dwSize = ctypes.sizeof(_PROCESSENTRY32)
                ok = k32.Process32First(snap, ctypes.byref(ent))
                guard = 0
                # guard 防异常驱动下死循环：Windows 进程数不会到 2 万
                while ok and guard < 20000:
                    guard += 1
                    exe = bytes(ent.szExeFile).split(b"\x00", 1)[0].decode("mbcs", "replace")
                    pairs.append((int(ent.th32ProcessID), int(ent.th32ParentProcessID), exe))
                    ok = k32.Process32Next(snap, ctypes.byref(ent))
            finally:
                k32.CloseHandle(snap)
            return pairs
        except Exception as e:  # noqa: BLE001
            log.debug("枚举进程树失败（冲突扫描按空集处理）: %s", e)
            return []

    @staticmethod
    def _descendants(roots: set[int]) -> set[int]:
        """按 parent-pid 关系展开子孙进程：内核的 DNS 辅助进程也属于「自己」。"""
        kids: dict[int, list[int]] = {}
        for pid, ppid, _exe in App._proc_pairs():
            kids.setdefault(ppid, []).append(pid)
        out: set[int] = set()
        stack = list(roots)
        while stack:
            for child in kids.get(stack.pop(), ()):
                if child not in out and child not in roots:
                    out.add(child)
                    stack.append(child)
        return out

    @staticmethod
    def _same_exe_ancestors(roots: set[int]) -> set[int]:
        """同名可执行文件的祖先链（PyInstaller 的 bootloader 就是同名父进程）。

        只往上走到「可执行文件名变了」为止：从 explorer.exe / cmd.exe 启动时第一跳
        就不同名，所以不会把 shell 或资源管理器误判成自己；而 onedir 打包出来的
        bootloader 与 python 子进程同名，正好收进来 —— 写防火墙/白名单规则时漏掉
        它等于漏掉自己的一半。
        """
        pairs = App._proc_pairs()
        if not pairs:
            return set()
        parent: dict[int, int] = {}
        exe: dict[int, str] = {}
        for pid, ppid, name in pairs:
            parent[pid] = ppid
            exe[pid] = name.lower()
        own = {exe[p] for p in roots if exe.get(p)}
        out: set[int] = set()
        for root in roots:
            cur = parent.get(root, 0)
            for _ in range(4):        # 打包器最多两层，4 层足够且防链式误伤
                if not cur or cur in out or cur in roots:
                    break
                if own and exe.get(cur, "") not in own:
                    break
                out.add(cur)
                cur = parent.get(cur, 0)
        return out

    # ══════════ 校园网（自动登录 / 适配，3.4.0）══════════
    def campus_status(self) -> dict[str, Any]:
        """给前端和 AI 用的校园网状态（不含密码）。"""
        st = campus.status()
        st["enabled"] = bool(self.settings.get("campus_enabled", False))
        st["interval"] = int(self.settings.get("campus_interval", 30) or 30)
        st["provider_cfg"] = str(self.settings.get("campus_provider", "auto") or "auto")
        st["user_cfg"] = str(self.settings.get("campus_user", "") or "")
        st["portal_cfg"] = str(self.settings.get("campus_portal", "") or "")
        st["template"] = str(self.settings.get("campus_template", "") or "")
        st["auto_open"] = bool(self.settings.get("campus_auto_open", False))
        st["has_pass"] = bool(self.settings.get("campus_pass", ""))
        return st

    def campus_save(self, cfg: dict[str, Any]) -> dict[str, Any]:
        """保存校园网配置。密码留空 = 不改（前端不显示、也不回传明文）。"""
        if not isinstance(cfg, dict):
            return {"ok": False, "error": "参数要是对象"}
        prov = str(cfg.get("provider") or "").strip().lower()
        if prov and prov not in campus.PROVIDERS:
            return {"ok": False, "error": f"不认识的认证方式：{prov}"}
        tpl = str(cfg.get("template") or "").strip()
        if tpl and not tpl.lower().startswith(("http://", "https://")):
            return {"ok": False, "error": "自定义登录地址要以 http:// 或 https:// 开头"}
        portal = str(cfg.get("portal") or "").strip()
        if portal and not portal.lower().startswith(("http://", "https://")):
            return {"ok": False, "error": "认证页地址要以 http:// 或 https:// 开头"}
        try:
            gap = int(cfg.get("interval") or 30)
        except (TypeError, ValueError):
            gap = 30
        gap = max(campus.MIN_INTERVAL, min(campus.MAX_INTERVAL, gap))

        with self._lock:
            if prov:
                self.settings["campus_provider"] = prov
            if "user" in cfg:
                self.settings["campus_user"] = str(cfg.get("user") or "").strip()[:64]
            pw = cfg.get("pass")
            if isinstance(pw, str) and pw:
                self.settings["campus_pass"] = pw
            if "portal" in cfg:
                self.settings["campus_portal"] = portal
            if "template" in cfg:
                self.settings["campus_template"] = tpl
            self.settings["campus_interval"] = gap
            if "auto_open" in cfg:
                self.settings["campus_auto_open"] = bool(cfg.get("auto_open"))
            self.settings["campus_enabled"] = bool(cfg.get("enabled"))
            self.settings.save()
        # 开关要立刻生效：关掉就停线程，打开就起线程（已起则不动）
        if self.settings.get("campus_enabled", False):
            try:
                campus.start(self)
            except Exception as e:  # noqa: BLE001
                log.warning("校园网守护启动失败: %s", e)
        else:
            try:
                campus.stop()
            except Exception:  # noqa: BLE001
                pass
        self._set(campus_enabled=bool(self.settings.get("campus_enabled")))
        self._changed()
        return {"ok": True, "campus": self.campus_status()}

    def campus_login_now(self, portal: str = "") -> dict[str, Any]:
        """手动「立即登录」：不依赖守护线程，跑一次完整流程。"""
        portal = str(portal or self.settings.get("campus_portal", "") or "")
        info: dict[str, Any] = {"online": False, "portal": portal, "kind": "", "detail": ""}
        if not portal:
            info = campus.discover()
            if info.get("online"):
                self._set(campus_online=True)
                return {"ok": True, "msg": "当前网络已经通了，不用登录",
                        "campus": self.campus_status()}
            portal = info.get("portal") or ""
            if portal:
                self.settings["campus_portal"] = portal
                try:
                    self.settings.save()
                except Exception:  # noqa: BLE001
                    pass
        res = campus.login(
            str(self.settings.get("campus_provider", "auto") or "auto"),
            portal,
            str(self.settings.get("campus_user", "") or ""),
            str(self.settings.get("campus_pass", "") or ""),
            str(self.settings.get("campus_template", "") or ""),
        )
        self._set(campus_online=bool(res.get("ok")), campus_portal=portal)
        if res.get("ok"):
            log.info("校园网手动登录成功（%s）", res.get("provider"))
            self.notify("校园网已登录")
            self.on_campus_online(campus.gateway())
        elif res.get("need_manual"):
            self.notify("校园网需要人工登录一次（有验证码）")
            if self.settings.get("campus_auto_open", False):
                try:
                    webbrowser.open(portal or str(res.get("url") or ""))
                except Exception:  # noqa: BLE001
                    pass
        self._changed()
        res["campus"] = self.campus_status()
        return res

    def on_campus_online(self, before_gw: str = "") -> None:
        """登录成功后：清 DNS 缓存、接回系统代理、网关变了就重启内核。

        这三件事单独做很容易忘：校园网掉线时系统代理会「让路」关掉，
        用户登录完发现网页还是打不开，其实是代理没接回来。
        """
        try:
            from . import netdoctor as _nd
            _nd.fix(self, "flush_dns")
        except Exception as e:  # noqa: BLE001
            log.debug("清 DNS 缓存失败: %s", e)
        if self.settings.get("system_proxy", True) and not self.state.get("sysproxy"):
            try:
                self.toggle_system_proxy(True, silent=True)
                log.info("校园网登录后重新接管系统代理")
            except Exception as e:  # noqa: BLE001
                log.warning("重新接管系统代理失败: %s", e)
        now_gw = campus.gateway()
        if before_gw and now_gw and before_gw != now_gw:
            log.info("校园网网关变了（%s → %s），重启内核重建连接", before_gw, now_gw)
            threading.Thread(target=self._restart_after_net, name="campus-restart",
                             daemon=True).start()

    def _restart_after_net(self) -> None:
        try:
            self.restart_kernel()
        except Exception as e:  # noqa: BLE001
            log.warning("换网关后重启内核失败: %s", e)

    # ────────────────────── 断网急救 ──────────────────────
    # 体检结果缓存在 state["netdoc"]：页面来回切不该重跑一遍（一轮 ~6 秒）。
    # 单项修复会顺带复检那一项，UI 就地刷新，不用整轮重来。
    def net_diagnose(self, refresh: bool = True) -> dict[str, Any]:
        from . import netdoctor

        if not refresh:
            with self._lock:
                cached = self.state.get("netdoc")
            if isinstance(cached, dict) and cached.get("checks"):
                return dict(cached, cached=True)
        # 体检要跑 10 来个系统调用，期间后台的健康探测必须让路（否则探测到的
        # 是「体检自己改出来的中间状态」，连续 3 次就误换节点）。
        # 这是用户点出来的同步请求，可以等一会儿；等不到也照跑，只是记一条。
        got = self._work_lock.acquire(timeout=15)
        if not got:
            log.warning("网络体检等待内核空闲超时，继续执行（结果可能受并发操作影响）")
        with self._lock:
            prev_busy = self.state.get("busy") or ""
        self._set(busy="网络体检")
        try:
            res = netdoctor.probe(self)
        finally:
            self._set(busy=prev_busy)
            if got:
                self._work_done()
        with self._lock:
            self.state["netdoc"] = res
        try:
            log.info("网络体检：%s（bad=%s warn=%s %.0fms）", res.get("level"),
                     res.get("bad"), res.get("warn"), res.get("elapsed_ms") or 0)
        except Exception:  # noqa: BLE001
            pass
        self._changed()
        return res

    def net_diagnose_async(self, refresh: bool = True) -> dict[str, Any]:
        """异步版体检：立刻返回，结果写进 state["netdoc"]，前端轮询 /api/state。

        同步接口一轮 6 秒起，浏览器点按钮时标签页会僵住，用户连点两下就叠成两轮
        并发（两轮互相把对方的中间状态当成网络故障，报出假的「DNS 不通」）。
        这里只做三件事：抢运行标志、起后台线程、回报 running；重复请求幂等。
        """
        if not refresh:
            # 吃缓存时不必起线程：和同步版保持同一份语义
            with self._lock:
                cached = self.state.get("netdoc")
            if isinstance(cached, dict) and cached.get("checks"):
                return dict(cached, cached=True)
        if getattr(self, "_netdoc_running", False):
            return {"ok": True, "running": True, "reused": True}
        self._netdoc_running = True
        self._set(netdoc_running=True, netdoc_error="")

        def _job() -> None:
            try:
                self.net_diagnose(True)
            except Exception as e:  # noqa: BLE001
                # 后台线程没人接异常：失败必须落进 state，否则前端永远看到
                # 「正在体检」，用户以为程序卡死
                log.warning("后台网络体检失败: %s", e)
                self._set(netdoc_error=f"体检失败：{e}")
            finally:
                self._netdoc_running = False
                self._set(netdoc_running=False)

        self._spawn("netdoc", _job)
        return {"ok": True, "running": True}

    def net_fix_one(self, action: str) -> dict[str, Any]:

        from . import netdoctor

        res = netdoctor.fix(self, action)
        # 单项修完，把新报告里对应那一条塞回去，避免 UI 拿着旧结论
        with self._lock:
            doc = self.state.get("netdoc")
        check = res.get("check")
        if isinstance(doc, dict) and check and doc.get("checks"):
            checks = [check if c.get("id") == check.get("id") else c for c in doc["checks"]]
            doc = dict(doc, checks=checks)
            bad = sum(1 for c in checks if c.get("level") == "bad")
            warn = sum(1 for c in checks if c.get("level") == "warn")
            doc["bad"], doc["warn"] = bad, warn
            doc["level"] = "bad" if bad else ("warn" if warn else "ok")
            with self._lock:
                self.state["netdoc"] = doc
            res["report"] = doc
            self._changed()
        try:
            log.info("网络急救：%s -> ok=%s", action, res.get("ok"))
        except Exception:  # noqa: BLE001
            pass
        return res

    def net_repair(self, actions: list[str] | None = None) -> dict[str, Any]:
        from . import netdoctor

        self._set(busy="网络急救")
        try:
            acts = [str(a) for a in (actions or []) if a]
            res = netdoctor.repair(self, acts or None)
        finally:
            self._set(busy="")
        try:
            doc = netdoctor.probe(self)
            with self._lock:
                self.state["netdoc"] = doc
            res["report"] = doc
        except Exception as e:  # noqa: BLE001
            log.warning("急救后复检失败: %s", e)
        self._changed()
        return res

    def net_report(self) -> str:
        from . import netdoctor

        with self._lock:
            doc = self.state.get("netdoc")
        return netdoctor.report_text(doc if isinstance(doc, dict) else {})

    def set_dns_running(self, on: bool) -> dict[str, Any]:
        """本地解析开关。断网急救的「拉起本地解析」直接调它。"""
        want = bool(on)
        try:
            self.settings["dns_guard"] = want
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            log.warning("保存 dns_guard 失败: %s", e)
        try:
            if want:
                guard = dnsguard.ensure()
                self._set(dns_running=guard.running, dns_reason=guard.reason)
            else:
                dnsguard.stop()
                self._set(dns_running=False, dns_reason="已关闭")
        except Exception as e:  # noqa: BLE001
            log.warning("切换本地解析失败: %s", e)
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}
        self._changed()
        return {"ok": True, "running": bool(self.state.get("dns_running")),
                "reason": str(self.state.get("dns_reason") or "")}

    def net_scan(self) -> dict[str, Any]:
        """查一遍有没有别的代理软件在抢系统代理 / 开着 TUN。"""
        from . import netguard

        try:
            info = netguard.scan(exclude_pids=self._self_pids())
            info["is_admin"] = netguard.is_admin()
            info["ok"] = True
        except Exception as e:  # noqa: BLE001
            log.warning("扫描代理冲突失败: %s", e)
            info = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        with self._lock:
            self.state["conflict"] = info
        self._changed()
        return info

    def net_fix(self, target: str, pids: list[int] | None = None,
                names: list[str] | None = None) -> dict[str, Any]:
        """target: sys（关系统代理）/ apps（结束进程）/ adapters（禁用网卡）。"""
        from . import netguard

        target = (target or "").strip()
        try:
            if target == "sys":
                # 关键顺序：先把「自己想开系统代理」的意图落盘关掉，
                # 否则健康看护线程 20 秒后会把代理又装回去，白清一场。
                self.settings["system_proxy"] = False
                try:
                    self.settings.save()
                except Exception as e:  # noqa: BLE001
                    log.warning("保存系统代理开关失败: %s", e)
                res = netguard.wipe_system_proxy()
                self._set(sysproxy=False)
                log.info("解除冲突：系统代理已清空 ok=%s", res.get("ok"))
            elif target == "apps":
                res = netguard.kill_apps([int(x) for x in (pids or [])])
                log.info("解除冲突：结束 %d 个进程", len(res.get("results") or []))
            elif target == "adapters":
                res = netguard.disable_adapters([str(x) for x in (names or [])])
                log.info("解除冲突：禁用 %d 张网卡", len(res.get("results") or []))
            else:
                return {"ok": False, "error": f"未知目标：{target}"}
        except Exception as e:  # noqa: BLE001
            log.exception("解除代理冲突失败")
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

        after = self.net_scan()
        return {"ok": bool(res.get("ok", True)), "detail": res, "scan": after}

    # ── 反馈 / 用户协议 ────────────────────────────────────────────────
    # ——— 实时连接 ———

    def connections(self, limit: int = 200) -> dict[str, Any]:
        """当前所有连接，按流量降序。

        内核自己会把 /connections 回成一坨（含每条连接的完整元数据），
        前端只需要「谁在用、走了哪个节点、用了多少流量」，所以这里先削一刀。
        """
        if not self.kernel.running():
            return {"ok": False, "error": "内核没在运行", "items": [], "down": 0, "up": 0}
        try:
            raw = self.api.connections()
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e), "items": [], "down": 0, "up": 0}

        conns = raw.get("connections") if isinstance(raw.get("connections"), list) else []
        items: list[dict[str, Any]] = []
        for c in conns:
            if not isinstance(c, dict):
                continue
            meta = c.get("metadata") if isinstance(c.get("metadata"), dict) else {}
            up = _num(c.get("upload"))
            down = _num(c.get("download"))
            chains = c.get("chains") if isinstance(c.get("chains"), list) else []
            items.append({
                "id": str(c.get("id") or ""),
                "host": str(meta.get("host") or meta.get("destinationIP") or ""),
                "dest": str(meta.get("destinationIP") or ""),
                "port": str(meta.get("destinationPort") or ""),
                "net": str(meta.get("network") or ""),
                "type": str(meta.get("type") or ""),
                "proc": str(meta.get("process") or meta.get("processPath") or ""),
                "rule": str(c.get("rule") or ""),
                "chain": str(chains[0]) if chains else "",
                "up": up,
                "down": down,
                "start": str(c.get("start") or ""),
            })
        items.sort(key=lambda x: -(x["down"] + x["up"]))
        return {
            "ok": True,
            "items": items[: max(1, min(int(limit), 1000))],
            "total": len(items),
            "down": _num(raw.get("downloadTotal")),
            "up": _num(raw.get("uploadTotal")),
        }

    def close_connection(self, cid: str = "") -> dict[str, Any]:
        if not cid:
            return {"ok": False, "error": "缺少连接 id"}
        try:
            self.api.close_connection(cid)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    def close_all_connections(self) -> dict[str, Any]:
        try:
            self.api.close_all_connections()
            # 全断之后内核要把现有 TCP 都拆掉，流量计数会立刻回落，通知前端刷一次
            self._changed()
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ——— TUN 模式 ———

    def _drop_tun_without_admin(self) -> bool:
        """普通权限却记着 TUN=on 时先把它关掉，返回是否改过。

        为什么必须在启动内核之前做：内核读到 tun.enable=true 却建不出 wintun 网卡
        （普通权限没有创建适配器的能力）会直接退出，结果是整台机器断网。最常见的
        触发场景是「上次用管理员开着 TUN，这次开机自启是普通权限」，用户只会看到
        「内核启动失败」，很难想到是 TUN 造成的（2026-11-17 真机确认）。
        """
        if not self.settings.get("tun") or netguard.is_admin():
            return False
        log.warning("TUN 需要管理员权限：本次以普通权限启动，已自动关闭 TUN"
                    "（下次用「以管理员身份运行」重开即可继续用 TUN）")
        self.settings["tun"] = False
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001
            log.warning("写回 tun=false 失败", exc_info=True)
        self._set(tun=False, tun_on=False, tun_reason="需要管理员权限，已自动关闭")
        return True

    def set_tun(self, on: bool) -> dict[str, Any]:
        """TUN 是内核层的虚拟网卡，改完必须重启内核才生效。

        和系统代理不是一回事：系统代理只影响读 WinINET/internet 选项的程序，
        TUN 会在内核里接管整台机器的流量（包括不认代理的命令行工具和游戏）。
        两者不能同时开——同时开会变成「流量进 TUN 又被系统代理再指回 7891」的死循环。
        """
        want = bool(on)
        if want and not netguard.is_admin():
            return {"ok": False, "error": "TUN 需要管理员权限：请退出程序，右键「以管理员身份运行」再开"}

        old = bool(self.settings.get("tun"))
        if old == want:
            return {"ok": True, "unchanged": True, "tun": want}

        # 整个切换过程（改配置 + 重启内核 + 失败回滚）都要独占内核，
        # 否则并发的体检/测速会在中间把内核又拉起来一次，回滚就成了空操作
        if not self._work_try():
            return {"ok": False, "error": "另一个任务正在进行，请稍后再切换", "tun": old}
        self._set(busy="切换 TUN")
        try:
            self.settings["tun"] = want
            self.settings.save()
            # 开 TUN 时把系统代理关掉，避免双重接管
            if want and self.settings.get("system_proxy"):
                self.settings["system_proxy"] = False
                self.settings.save()
                try:
                    sysproxy.disable()
                except Exception:  # noqa: BLE001
                    log.warning("关系统代理失败（继续开 TUN）", exc_info=True)
            # 只改 settings 不重写 config.yaml 是没用的：内核启动读的是那个文件。
            # 1.2.6 及以前漏了这一步，表现为 set_tun 返回成功、state.tun=true，
            # 但内核 /configs 里 tun.enable 仍是 false（2026-11-17 真机确认）。
            cached = subscription.load_cache()
            if not cached:
                self.settings["tun"] = old
                self.settings.save()
                return {"ok": False, "error": "没有订阅缓存，无法重写内核配置", "tun": old}
            sub = subscription.normalize(cached)
            configgen.write(self._build_cfg(sub))
            if want and not (BIN / "wintun.dll").is_file():
                self.settings["tun"] = old
                self.settings.save()
                return {"ok": False, "error": "bin 目录缺 wintun.dll，TUN 起不来", "tun": old}
            ok = self.restart_kernel()
            if not ok:
                self.settings["tun"] = old
                self.settings.save()
                return {"ok": False, "error": "内核重启失败，已回滚", "tun": old}
            self._set(tun=want, tun_on=want)
            return {"ok": True, "tun": want}
        except Exception as e:  # noqa: BLE001
            log.exception("切换 TUN 失败")
            self.settings["tun"] = old
            try:
                self.settings.save()
            except Exception:  # noqa: BLE001
                pass
            return {"ok": False, "error": f"{type(e).__name__}: {e}", "tun": old}
        finally:
            self._set(busy="")
            self._work_done()

    def feedback_send(self, title: str, detail: str, email: str = "") -> dict[str, Any]:
        from . import feedback

        try:
            info = feedback.build(self, title, detail, email)
            self.notify("已生成反馈文件，可在弹出的目录里找到")
            return info
        except Exception as e:  # noqa: BLE001
            log.exception("生成反馈失败")
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def feedback_open(self, path: str = "") -> dict[str, Any]:
        from . import feedback

        return {"ok": feedback.open_dir(path)}

    def agree(self, version: str = "") -> dict[str, Any]:
        """记下用户同意的那一版协议。版本变了会重新弹一次。"""
        from . import __version__ as _v

        ver = str(version or _v)
        self.settings["agreed_version"] = ver
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            log.warning("保存协议同意状态失败: %s", e)
            return {"ok": False, "error": str(e)}
        self._set(agreed=ver)
        log.info("用户已同意使用协议 %s", ver)
        return {"ok": True, "agreed": ver}

    def update_check(self, force: bool = False) -> dict[str, Any]:
        """查 GitHub 最新 release。结果写进 state["update"]，前端轮询就能看到。

        只查不装：装要用户点一下，谁也不想某个后台线程把自己刚调好的东西换掉。
        """
        from . import updater

        repo = str(self.settings.get("update_repo") or "").strip()
        cur = _version()
        if not repo:
            info = {"ok": False, "error": "未配置 update_repo", "current": cur}
        else:
            port = _int(self.settings.get("mixed_port"), 7891, 1024, 65535)
            try:
                info = updater.check(repo, cur, local_port=port)
            except Exception as e:  # noqa: BLE001
                info = {"ok": False, "error": f"{type(e).__name__}: {e}", "current": cur}
            if info.get("ok") and info.get("has_update") and force:
                log.info("发现新版本 %s（当前 %s）", info.get("latest"), cur)
                self.notify(f"有新版本 {info.get('latest')}，控制台可一键更新")
            # 版本号从 3.x 重编成 1.x：远端「更小」不代表更旧，
            # 不解释一句的话用户只会看到「已是最新」而错过真正的更新。
            latest = str(info.get("latest") or "")
            if info.get("ok") and not info.get("has_update") and latest and latest != cur:
                try:
                    from .updater import parse_version  # 同一条解析规则，别写两套
                    a_, b_ = parse_version(latest), parse_version(cur)
                    n_ = max(len(a_ or ()), len(b_ or ()))
                    pad = lambda v: tuple(v) + (0,) * (n_ - len(v))  # noqa: E731
                    if a_ and b_ and pad(a_) < pad(b_):
                        info["note"] = (f"远端最新标签是 v{latest}，低于本机的 v{cur}："
                                        "版本号已从 3.x 重编为 1.x，历史标签保持原样。")
                except Exception:  # noqa: BLE001
                    pass
        with self._lock:
            self.state["update"] = {**info, "checked_at": time.time(), "installing": False}
        self._changed()
        return info

    def update_set_repo(self, repo: str) -> dict[str, Any]:
        """设置页填的更新仓库。写盘后立刻重查一次，用户点一下就能看到结果。"""
        from . import updater

        ok, cleaned, err = updater.normalize_repo(repo)
        if not ok:
            return {"ok": False, "error": err}
        self.settings["update_repo"] = cleaned
        try:
            self.settings.save()
        except Exception as e:  # noqa: BLE001
            log.warning("保存 update_repo 失败: %s", e)
            return {"ok": False, "error": str(e)}
        with self._lock:
            self.state["update"] = {}
        self._changed()
        log.info("更新仓库已设为 %s", cleaned)
        info = self.update_check(force=True)
        return {"ok": True, "repo": cleaned, "check": info}

    def update_apply(self, confirm: bool = False) -> dict[str, Any]:
        """下载 → 校验 → 解压 → 交给外部脚本替换，然后自己退出。

        整段在后台跑：安装包 70MB 起步，不能堵住 HTTP 线程。
        confirm=True 表示用户已看过「这个更新包没有 SHA256 校验和」并坚持安装：
        自动更新路径绝不越过校验，只有人手点一次才放行。
        """
        with self._lock:
            if self._update_busy:
                return {"ok": False, "error": "已经在更新中了"}
            info = dict(self.state.get("update") or {})
            if not info.get("has_update") or not info.get("zip_url"):
                return {"ok": False, "error": "当前没有可安装的新版本"}
            self._update_busy = True      # 与判断同一把锁，防双击下两份包
        self._spawn("update-apply", lambda: self._do_update(info, bool(confirm)))
        return {"ok": True, "queued": info.get("latest")}

    def _do_update(self, info: dict[str, Any], confirm: bool = False) -> None:
        from . import updater

        def prog(done: int, total: int) -> None:
            # done/total 都是字节：界面上既画百分比，也把 MB 写出来，
            # 网慢的时候能看出到底是在动还是卡死。
            if total > 0:
                mb = f"{done / 1048576:.1f} / {total / 1048576:.1f} MB"
            else:
                mb = f"{done / 1048576:.1f} MB"
            stage = "校验并解压" if total and done >= total else "下载安装包"
            self._set_progress("update", done, total, f"{stage} · {mb}")

        try:
            self._set(busy="更新中")
            self._set_progress("update", 0, 0, "连接 GitHub…")
            port = _int(self.settings.get("mixed_port"), 7891, 1024, 65535)
            payload = updater.prepare(info, local_port=port, on_progress=prog,
                                     confirm=confirm)
            self._set_progress("update", 1, 1, "覆盖文件")
            bat = updater.stage(payload, updater.update_workdir())
            updater.launch(bat)
            log.info("更新器已启动，准备退出：%s", bat)
            self._set(update={**info, "installing": True, "checked_at": time.time()})
            # 更新场景下进程必须死透：update.cmd 要等到 VPNTray.exe 消失才敢覆盖文件。
            # 所以这里不指望托盘消息泵能干净收尾（hwnd 丢了、UI 线程卡在模态里都会挂住），
            # 先把内核和系统代理收干净，然后硬退出。
            try:
                self.shutdown()
            except Exception:  # noqa: BLE001
                log.exception("更新前清理失败（继续退出）")
            try:
                if self.on_quit:
                    self.on_quit()
            except Exception:  # noqa: BLE001
                log.warning("更新时关闭托盘失败（继续退出）")
            time.sleep(1.0)
            log.info("更新：强制退出进程，等待 update.cmd 覆盖文件")
            os._exit(0)
        except updater.UpdateError as e:
            msg = str(e)
            # 缺校验和不是「更新坏了」，是「需要人点头」：单独标出来，界面给一个
            # 「仍然安装」按钮，自动更新流程永远走不到这里（confirm=False 时抛错）
            need = "SHA256" in msg and not confirm
            log.warning("更新%s：%s", "等待用户确认" if need else "失败", msg)
            self._set(busy="")
            with self._lock:
                self.state["update"] = {**info, "ok": False, "error": msg,
                                        "need_confirm": need,
                                        "checked_at": time.time(), "installing": False}
            self._changed()
            if not need:
                self.notify(f"更新失败：{msg}")
        except Exception as e:  # noqa: BLE001
            log.exception("更新异常")
            self._set(busy="")
            with self._lock:
                self.state["update"] = {**info, "ok": False, "error": f"{type(e).__name__}: {e}",
                                        "checked_at": time.time(), "installing": False}
            self._changed()
        finally:
            self._update_busy = False
            self._set_progress()

    def _loop_update(self) -> None:
        """启动 45 秒后查一次（别和启动抢带宽），之后按 update_interval_hours 复查。"""
        if self._stop.wait(45):
            return
        try:
            self.update_check(force=True)
        except Exception as e:  # noqa: BLE001
            log.debug("检查更新异常: %s", e)
        hours = int(self.settings.get("update_interval_hours", 12) or 0)
        if hours <= 0:
            return
        while not self._stop.wait(hours * 3600):
            try:
                self.update_check(force=True)
            except Exception as e:  # noqa: BLE001
                log.debug("检查更新异常: %s", e)
