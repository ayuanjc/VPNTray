"""AI 出口守卫：把出口画像、档案、探针、自洽检查串成一条业务线。

为什么单独一层而不是塞进 app.py：app.py 已经 3200 行、管着内核/订阅/规则/系统代理
四摊事，再往里加锁 IP 的逻辑没人敢动。这一层只依赖四样东西 —— settings、MihomoAPI、
一个「内核现在能不能独占」的开关、一个通知回调 —— 所以它可以在测试里完整跑。

三条硬规矩：
  1) 重建画像必须**独占**内核。上一次 55 个节点全部假失败，就是 App 自己的
     「验证节点」任务在同一个 selector 上抢，两边互相打断。
  2) 档案组内部的粘性拦截只作用于 AI- 开头的组。用户切主组不影响档案出口
     —— 每个档案有自己的组和自己的 listener 端口，这是设计上的隔离。
  3) 出口 IP 变了要**立刻**说，且说清楚变的是哪个档案、从哪到哪。漂移是本产品
     最贵的错误：服务端一旦看到换 IP，之前所有的"看起来像本地人"都作废。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

from . import ai_exitmap, aiaccounts, aiconsist, aiprobe

log = logging.getLogger("aisticky")

GROUP_PREFIX = aiaccounts._GROUP_PREFIX  # "AI-"

# 一次画像最多跑多久。55 个节点 × (0.35s settle + ~1.5s 探测) ≈ 100s，
# 给到 300s 是为了留出节点都慢的时候的余量。
BUILD_BUDGET_S = 300


class AiSticky:
    def __init__(self, settings, api, *, port: int = 7891,
                 acquire: Callable[[], bool] | None = None,
                 release: Callable[[], None] | None = None,
                 notify: Callable[[str, str], None] | None = None) -> None:
        self.settings = settings
        self.api = api
        self.port = int(port)
        self._acquire = acquire or (lambda: True)
        self._release = release or (lambda: None)
        self._notify = notify or (lambda *a: None)
        self._lock = threading.RLock()
        self._last_probe = 0.0
        self._v6_notified = ""
        self._building = False
        self._progress: tuple[int, int, str, str] = (0, 0, "", "")
        self.db = aiaccounts.load()

    # ——— 基础 ———
    def reload(self) -> dict[str, Any]:
        self.db = aiaccounts.load()
        return self.db

    def profiles(self) -> list[dict[str, Any]]:
        return list(self.db.get("profiles") or [])

    def exitmap(self) -> dict[str, Any] | None:
        return ai_exitmap.load()

    def interval(self) -> int:
        return max(120, min(3600, int(self.settings.get("ai_probe_interval") or 600)))

    @property
    def building(self) -> bool:
        return self._building

    # ——— 粘性拦截 ———
    def guard_select(self, name: str, group: str = "") -> tuple[bool, str]:
        """往 AI 档案组里切节点时的粘性校验。非档案组一律放行。

        放行理由是设计本身：每个档案有自己的组 + listener 端口，切主组不改变
        档案出口。真正需要拦的只有「有人直接把档案组切到别的 IP 的节点上」。
        """
        if not bool(self.settings.get("ai_sticky", True)):
            return True, ""
        g = str(group or "")
        if not g.startswith(GROUP_PREFIX):
            return True, ""
        pid = g[len(GROUP_PREFIX):]
        prof = aiaccounts.get(self.db, pid)
        if prof is None:
            return True, ""
        ok, why = aiaccounts.assign_node(prof, name, self.exitmap())
        if ok:
            prof["bind_node"] = name
            aiaccounts.save(self.db)
        return ok, why

    # ——— 漂移 + 探针（由健康巡检周期性调用）———
    def tick(self, force: bool = False) -> dict[str, Any]:
        """一轮：查出口 → 比对锁定 IP → 探服务。返回本轮结果摘要。"""
        now = time.time()
        if not force and now - self._last_probe < self.interval():
            return {"skipped": True}
        self._last_probe = now
        out: dict[str, Any] = {"exit": None, "drifts": [], "probes": 0}
        info = ai_exitmap.trace_exit(self.port)
        if info and info.get("ip"):
            out["exit"] = info
        ip = str((info or {}).get("ip") or "")
        if ip and ai_exitmap.is_v6(ip) and self._v6_notified != ip:
            # 出口从 v4 掉到 v6：地址族变了，风控基本当成另一台设备。
            # 按 IP 去重，别每 10 分钟提醒同一件事。
            self._v6_notified = ip
            out["v6"] = True
            self._notify("AI 出口是 IPv6",
                         f"{ip} —— 地址族一变多数服务会当成新设备，建议换 IPv4 出口的节点重锁")
        interval_s = self.interval()
        touched = False
        for prof in self.profiles():
            if not bool(prof.get("enabled", True)):
                continue
            if ip:
                ent = aiaccounts.note_exit(prof, ip)
                if ent:
                    out["drifts"].append({"id": prof.get("id"),
                                          "from": ent.get("from"), "to": ent.get("to")})
                    if bool(self.settings.get("ai_drift_alert", True)):
                        self._notify(f"AI 出口漂移：{prof.get('name') or prof.get('id')}",
                                     f"{ent.get('from')} → {ent.get('to')}，锁定的是 {ent.get('locked')}")
                touched = True
            svc = str(prof.get("service") or "")
            result = aiprobe.cached(svc, ip, interval_s) if ip else None
            if result is None and ip:
                result = aiprobe.probe(svc, self.port)
                aiprobe.remember(result, ip)
                out["probes"] = int(out["probes"]) + 1
            if result:
                prof.setdefault("last_probe", {})[svc] = result
                touched = True
        if touched:
            aiaccounts.save(self.db)
        return out

    # ——— 画像重建 ———
    def rebuild(self, nodes: list[str], group: str = "",
                on_progress: Callable[[int, int, str, str], None] | None = None) -> dict[str, Any]:
        """独占重建出口画像。拿不到独占权就直接返回失败，不硬跑。"""
        group = group or str(self.settings.get("main_group") or "节点选择")
        if self._building:
            return {"ok": False, "error": "画像正在重建中"}
        if not self._acquire():
            return {"ok": False, "error": "内核正被其它任务占用（测速/体检），稍后再试"}
        with self._lock:
            self._building = True
        cur = ""
        try:
            try:
                cur = self.api.current(group)
            except Exception:  # noqa: BLE001
                cur = ""

            def _prog(done: int, total: int, name: str, stage: str) -> None:
                self._progress = (done, total, name, stage)
                if on_progress:
                    on_progress(done, total, name, stage)

            m = ai_exitmap.build(nodes, self.api, self.port, group=group,
                                 budget_s=BUILD_BUDGET_S, on_progress=_prog)
            ai_exitmap.save(m)
            # 画像变了 → 每个档案的可用节点池跟着变
            for prof in self.profiles():
                aiaccounts.refresh_pool(prof, m)
            aiaccounts.save(self.db)
            log.info("出口画像完成：%d 个出口 / %d 个节点可用（失败 %d）",
                     len(m.get("exits") or {}), m.get("nodes_ok") or 0,
                     len(m.get("failed") or {}))
            return {"ok": True, "exitmap": m}
        except Exception as e:  # noqa: BLE001
            log.warning("出口画像失败: %s", e)
            return {"ok": False, "error": str(e)[:300]}
        finally:
            if cur:
                try:
                    self.api.select(group, cur)     # 画像跑完必须切回用户原来的节点
                except Exception:  # noqa: BLE001
                    log.warning("画像结束后切回 %s 失败", cur)
            with self._lock:
                self._building = False
                self._progress = (0, 0, "", "")
            self._release()

    # ——— 给 UI 的完整状态 ———
    def exit_ip(self) -> str:
        """当前主组节点对应的出口 IP（查画像）。查不到返回空 —— 画像没建时这里
        不该去联网试，那会把面板的轮询拖成几秒一次。"""
        m = self.exitmap()
        if not m:
            return ""
        cur = ""
        try:
            cur = str(self.api.current(str(self.settings.get("main_group") or "节点选择")) or "")
        except Exception:  # noqa: BLE001
            cur = ""
        return ai_exitmap.ip_of(m, cur) if cur else ""

    def loc(self) -> str:
        """当前出口国家，用于自洽检查。取最近一次画像里当前节点所属的出口。"""
        m = self.exitmap()
        if not m:
            return ""
        ip = self.exit_ip()
        return ai_exitmap.loc_of(m, ip) if ip else ""

    def state(self) -> dict[str, Any]:
        m = self.exitmap()
        fresh = ai_exitmap.freshness(m) if m else {"ok": False}
        loc = self.loc()
        svc = str((self.profiles()[0].get("service") if self.profiles() else "") or "anthropic")
        try:
            consist = aiconsist.check(svc, loc)
        except Exception as e:  # noqa: BLE001
            consist = {"items": [], "score": 0, "ok": True, "error": str(e)[:120]}
        done, total, name, stage = self._progress
        return {
            "sticky": bool(self.settings.get("ai_sticky", True)),
            "view": str(self.settings.get("ai_view") or "simple"),
            "port_base": int(self.settings.get("ai_port_base") or 17891),
            "probe_interval": self.interval(),
            "purity_floor": int(self.settings.get("ai_purity_floor") or 60),
            "building": self._building,
            "progress": {"done": done, "total": total, "node": name, "stage": stage},
            "exitmap": {
                "exists": bool(m),
                "built_at": (m or {}).get("built_at"),
                "age_s": fresh.get("age_s"),
                "stale": fresh.get("stale", True),
                "exits": len((m or {}).get("exits") or {}),
                "nodes_ok": (m or {}).get("nodes_ok") or 0,
                "v6_nodes": len(ai_exitmap.v6_nodes(m)),
                "failed": len((m or {}).get("failed") or {}),
            },
            "profiles": [aiaccounts.summary(p) for p in self.profiles()],
            "consist": consist,
            "services": [{"key": k, "label": aiaccounts.SERVICE_LABEL.get(k, k)}
                         for k in aiaccounts.SERVICES],
        }

    def pool_of(self, ip: str) -> list[str]:
        return ai_exitmap.pool(self.exitmap(), ip)

    def save(self) -> None:
        aiaccounts.save(self.db)
