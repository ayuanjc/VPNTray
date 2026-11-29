"""出口画像：把节点按「实际出口公网 IP」聚类。

为什么这件事必须独立于健康检查：遍历节点要让内核反复改 selector，任何同时在跑的
测速/验证任务都会把请求打到「正在切一半」的通道上，采样立刻变噪声 —— 实测过
55 个节点全部假失败，原因是 App 自己的「验证节点」在抢同一个 selector。所以
build() 要求调用方先进入独占状态（暂停后台验证/测速），并自己负责最后切回原节点。

代价：N 节点 ×（切换 ~0.3s + trace ~0.5s），100 节点约 80 秒。频率是「订阅更新后 /
用户点重建 / 每天一次」，不是实时。

为什么用 cdn-cgi/trace 而不是 One-IP：一次纯文本请求同时给出 ip / loc / colo，
无鉴权、不涉及任何账号凭据、免费。它只回答「链路通不通 + 出口是谁」，至于
「AI 服务接不接受」是 aiprobe 的事 —— 两者不能混成一个分数，否则永远说不清
到底是节点坏了还是地区被拒。
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Iterable

import requests

from .paths import DATA

log = logging.getLogger("ai_exitmap")

VERSION = 1
EXITMAP = DATA / "ai_exitmap.json"

# 依次尝试：cloudflare 最稳；chatgpt/claude 的 trace 是同一套边缘节点，
# 某个域名被地区策略挡住时还能靠另一个拿到出口。
TRACE_URLS = (
    "https://www.cloudflare.com/cdn-cgi/trace",
    "https://chatgpt.com/cdn-cgi/trace",
    "https://claude.ai/cdn-cgi/trace",
)

# 切换 selector 后给内核的稳定时间。太短会读到上一个节点的出口，
# 这正是「同 IP 组里出现不该出现的节点」的成因。
SETTLE_S = 0.35


def parse_trace(text: str) -> dict[str, str]:
    """解析 cloudflare trace 的 key=value 文本。纯函数，便于测试。"""
    out: dict[str, str] = {}
    for line in (text or "").splitlines():
        k, sep, v = line.partition("=")
        if not sep:
            continue
        k, v = k.strip(), v.strip()
        if k and v:
            out[k] = v
    return out


def trace_exit(port: int, timeout: float = 6.0) -> dict[str, str] | None:
    """经本地混合端口问一次出口。失败返回 None（这个节点本轮跳过）。"""
    proxies = {"http": f"http://127.0.0.1:{port}",
               "https": f"http://127.0.0.1:{port}"}
    for url in TRACE_URLS:
        try:
            with requests.Session() as s:
                s.trust_env = False
                r = s.get(url, timeout=timeout, proxies=proxies)
                if r.status_code != 200:
                    continue
                d = parse_trace(r.text)
                if d.get("ip"):
                    d["source"] = url
                    return d
        except Exception as e:  # noqa: BLE001
            log.debug("trace %s 失败: %s", url, e)
            continue
    return None


def build(nodes: Iterable[str], api: Any, port: int, *, group: str,
          budget_s: int = 300, probe: Callable[[], dict[str, str] | None] | None = None,
          settle: float = SETTLE_S,
          on_progress: Callable[[int, int, str, str], None] | None = None) -> dict[str, Any]:
    """逐个节点测出口并聚类。

    group 是真正承载节点的 selector（通常是主策略组「🚀节点选择」）——
    api.select 的签名是 select(group, name)，漏了组名切不动任何东西。

    probe / settle 可注入：测试里换成假探针，零网络、零等待。
    """
    nodes = [str(n) for n in nodes]
    probe = probe or (lambda: trace_exit(port))
    started = time.time()
    exits: dict[str, dict[str, Any]] = {}
    node_map: dict[str, str] = {}
    failed: dict[str, str] = {}

    done = 0
    for i, name in enumerate(nodes):
        if budget_s and time.time() - started > budget_s:
            for rest in nodes[i:]:
                failed[rest] = "超预算未测"
            log.warning("出口画像超出 %ss 预算，剩余 %d 个节点未测", budget_s, len(nodes) - i)
            break
        try:
            api.select(group, name)
        except Exception as e:  # noqa: BLE001
            failed[name] = f"切换失败: {e}"
            done += 1
            if on_progress:
                on_progress(done, len(nodes), name, "switch-failed")
            continue
        if settle:
            time.sleep(settle)
        info = probe()
        done += 1
        if not info or not info.get("ip"):
            failed[name] = "出口不可测"
            if on_progress:
                on_progress(done, len(nodes), name, "no-exit")
            continue

        ip = str(info["ip"])
        ent = exits.get(ip)
        if ent is None:
            ent = exits[ip] = {
                "ip": ip,
                "loc": str(info.get("loc") or "").upper(),
                "colo": str(info.get("colo") or "").upper(),
                "nodes": [],
            }
        ent["nodes"].append(name)
        node_map[name] = ip
        if on_progress:
            on_progress(done, len(nodes), name, ip)

    return {
        "version": VERSION,
        "built_at": int(time.time()),
        "duration_ms": int((time.time() - started) * 1000),
        "group": group,
        "nodes_total": len(nodes),
        "nodes_ok": len(node_map),
        "exits": exits,
        "node_map": node_map,
        "failed": failed,
    }


def is_v6(ip: str) -> bool:
    """出口地址是不是 IPv6。

    为什么单独判：服务端看的不只是 IP 值，还有地址族 —— 同一个隧道从 v4 换成
    v6，多数风控会当成「另一台设备」，比换一个好 IP 还糟。
    """
    return ":" in (ip or "")


def v6_nodes(exitmap: dict[str, Any] | None) -> list[str]:
    """画像里出口是 IPv6 的节点名（真机实测 55 个节点里有 3 个）。"""
    out: list[str] = []
    exits = (exitmap or {}).get("exits") or {}
    for ip, info in exits.items():
        if is_v6(ip):
            out.extend(list((info or {}).get("nodes") or []))
    return out


def pool(exitmap: dict[str, Any] | None, ip: str) -> list[str]:
    """某个出口 IP 下的全部节点 —— 「同 IP 热切」的候选池。"""
    if not exitmap or not ip:
        return []
    ent = (exitmap.get("exits") or {}).get(ip) or {}
    return [str(n) for n in (ent.get("nodes") or [])]


def ip_of(exitmap: dict[str, Any] | None, node: str) -> str:
    """节点对应的出口 IP；画像里没有就是空串（未知，不等于不匹配）。"""
    if not exitmap:
        return ""
    return str((exitmap.get("node_map") or {}).get(node) or "")


def loc_of(exitmap: dict[str, Any] | None, ip: str) -> str:
    if not exitmap or not ip:
        return ""
    return str(((exitmap.get("exits") or {}).get(ip) or {}).get("loc") or "")


def rank_pool(exitmap: dict[str, Any] | None, ip: str,
              delays: dict[str, Any] | None = None,
              current: str = "") -> list[str]:
    """把同 IP 的节点排成「先用谁」：当前节点优先，其次延迟低的。

    为什么要 current 优先：热切的目的只是换一条链路，出口 IP 不变；能不动就不动，
    因为每次切换都会短暂地让 mihomo 重建连接，正在跑的流会断一下。
    """
    names = pool(exitmap, ip)
    d = delays or {}

    def key(n: str) -> tuple[int, int, str]:
        ms = d.get(n)
        return (0 if n == current else 1,
                int(ms) if isinstance(ms, (int, float)) and ms > 0 else 10 ** 6,
                n)

    return sorted(names, key=key)


def freshness(exitmap: dict[str, Any] | None, ttl_s: int = 86400) -> dict[str, Any]:
    """画像新旧。UI 要能说清「这张表是几小时前的」，否则用户会拿过期数据做决定。"""
    if not exitmap or not exitmap.get("built_at"):
        return {"ok": False, "age_s": None, "stale": True, "built_at": None}
    age = int(time.time()) - int(exitmap["built_at"])
    return {"ok": True, "age_s": age, "stale": age > ttl_s,
            "built_at": int(exitmap["built_at"])}


def load() -> dict[str, Any] | None:
    try:
        with open(EXITMAP, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or not d.get("exits"):
        return None
    return d


def save(exitmap: dict[str, Any]) -> str:
    EXITMAP.parent.mkdir(parents=True, exist_ok=True)
    tmp = EXITMAP.with_name(EXITMAP.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(exitmap, f, ensure_ascii=False, indent=2)
    tmp.replace(EXITMAP)
    log.info("出口画像已保存：%d 个出口 / %d 个节点",
             len(exitmap.get("exits") or {}), exitmap.get("nodes_ok") or 0)
    return str(EXITMAP)
