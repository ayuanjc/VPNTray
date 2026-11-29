"""服务可接受性探针：出口到底被不被目标服务接受。

铁律：探针**不带任何用户凭据**。带 key 去试，等于主动把账号送进风控样本 ——
一次 401 比一百次匿名请求更容易被关联。

为什么不能用「TCP 通不通」代替：香港节点到 api.openai.com 的 TCP 是通的，
握手阶段被 RST，表现出来是 SSL EOF；同一时刻 google / github 全绿。所以
必须分状态判，而且要把「地区封」和「TLS 被中间设备掐」分开 —— 前者换地区，
后者也换地区，但两者的解释完全不同，用户看到的提示必须不一样。
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

import requests

from .paths import DATA

log = logging.getLogger("aiprobe")

CACHE = DATA / "ai_probe_cache.json"

# 状态全集。文档写「五态」，实现上把 tls_blocked 单独列出来：它和 unreachable
# 的动作一样（都换），但原因差得远，混在一起会让用户以为节点死了。
STATES = ("ok", "challenge", "region_blocked", "rate_limited",
          "tls_blocked", "unreachable")
GOOD = frozenset({"ok"})
BAD = frozenset({"region_blocked", "tls_blocked", "unreachable"})

SERVICES: dict[str, dict[str, str]] = {
    "openai": {"url": "https://chatgpt.com/cdn-cgi/trace", "expect": "200"},
    "anthropic": {"url": "https://claude.ai/cdn-cgi/trace", "expect": "200"},
    "gemini": {"url": "https://gemini.google.com/", "expect": "200/302"},
    "xai": {"url": "https://api.x.ai/", "expect": "401"},
    "perplexity": {"url": "https://www.perplexity.ai/", "expect": "200"},
}

# 挑战页特征。Cloudflare 的 challenge 在不同站点长得不一样，但这段文本稳定。
_CHALLENGE_HINTS = (
    "just a moment", "cf-challenge", "challenge-platform", "attention required",
    "verify you are human", "checking your browser", "captcha",
    "enable javascript and cookies to continue",
)
# 地区封禁特征
_REGION_HINTS = (
    "not available in your country", "unsupported_country", "unsupported country",
    "not available in your region", "unavailable_country", "country_not_supported",
    "not supported in your country", "service is not available",
)

_LABEL = {
    "ok": "可用",
    "challenge": "被挑战（IP 信誉不足）",
    "region_blocked": "地区被封",
    "rate_limited": "被限流",
    "tls_blocked": "TLS 被阻断",
    "unreachable": "连不上",
}


def label(state: str) -> str:
    return _LABEL.get(state, state)


def classify_http(status: int, headers: Any = None, body: str = "") -> str:
    """把一次 HTTP 响应判成状态。纯函数，五态矩阵的全部逻辑都在这里。"""
    h = {str(k).lower(): str(v).lower() for k, v in dict(headers or {}).items()}
    text = (body or "")[:20000].lower()

    if status == 429:
        return "rate_limited"
    if status == 451:
        return "region_blocked"
    if any(x in text for x in _REGION_HINTS):
        return "region_blocked"
    if "challenge" in h.get("cf-mitigated", ""):
        return "challenge"
    if any(x in text for x in _CHALLENGE_HINTS):
        return "challenge"
    if status in (200, 201, 204, 301, 302, 304, 401, 404):
        # 401 是「可达且没被地区拦」的正常表现（x.ai 不带 key 就该 401）；
        # 404 说明域名解析、TLS、路由全通，只是这个路径不存在。
        return "ok"
    if status in (403, 503):
        # 403 没有任何特征文本时按挑战处理：Cloudflare 的默认拦截就是挑战，
        # 而真地区封会带上面那批关键词之一。
        return "challenge"
    if 500 <= status < 600:
        return "unreachable"
    return "ok"


def classify_error(exc: BaseException) -> str:
    """异常 → 状态。区分「TLS 被掐」和「根本连不上」是这一层的价值。"""
    name = type(exc).__name__
    text = f"{name}: {exc}"
    low = text.lower()
    if "ssl" in low or "certificate" in low or "wrong_version_number" in low:
        return "tls_blocked"
    if "eof" in low or "reset" in low or "10054" in low or "10053" in low:
        # TCP 建起来了但对端把连接重置 —— 典型的中间设备掐 TLS 握手。
        return "tls_blocked"
    return "unreachable"


def probe(service: str, port: int, timeout: float = 12.0) -> dict[str, Any]:
    """探一个服务。走本地混合端口，不带任何凭据，只用 GET。"""
    meta = SERVICES.get(service) or {}
    url = meta.get("url") or ""
    if not url:
        return {"service": service, "state": "unreachable", "status": None,
                "ms": 0, "brief": "未知服务", "ts": int(time.time()), "url": ""}
    proxies = {"http": f"http://127.0.0.1:{port}",
               "https": f"http://127.0.0.1:{port}"}
    started = time.time()
    try:
        with requests.Session() as s:
            s.trust_env = False
            s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            r = s.get(url, timeout=timeout, proxies=proxies, allow_redirects=True)
        ms = int((time.time() - started) * 1000)
        state = classify_http(r.status_code, r.headers, r.text[:20000])
        return {"service": service, "state": state, "status": int(r.status_code),
                "ms": ms, "brief": f"HTTP {r.status_code}", "ts": int(time.time()),
                "url": url}
    except Exception as e:  # noqa: BLE001
        state = classify_error(e)
        return {"service": service, "state": state, "status": None,
                "ms": int((time.time() - started) * 1000),
                "brief": f"{type(e).__name__}: {str(e)[:120]}",
                "ts": int(time.time()), "url": url}


def probe_all(port: int, services: list[str] | None = None,
              timeout: float = 12.0) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name in (services or list(SERVICES)):
        out[name] = probe(name, port, timeout)
    return out


# ——— 缓存与节流 ———
# 同一个出口 IP 没必要十分钟内问第二次：既浪费流量，也会让共享 IP 更快被限流。
# 键带 IP 而不是只带服务名 —— 换了节点，之前那条结论立刻失效。

def _load_cache() -> dict[str, Any]:
    try:
        with open(CACHE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(d: dict[str, Any]) -> None:
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE.with_name(CACHE.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    tmp.replace(CACHE)


def cached(service: str, ip: str, interval_s: int = 600) -> dict[str, Any] | None:
    """有新鲜结论就复用；没有返回 None，调用方去真探。"""
    if not ip:
        return None
    d = _load_cache()
    ent = d.get(f"{service}|{ip}")
    if not isinstance(ent, dict):
        return None
    if int(time.time()) - int(ent.get("ts") or 0) > interval_s:
        return None
    return ent


def remember(result: dict[str, Any], ip: str) -> None:
    if not ip or not result.get("service"):
        return
    d = _load_cache()
    d[f"{result['service']}|{ip}"] = result
    # 只留最近 400 条：机场节点会换，旧 IP 的结论没有复用价值，但也不能无限长。
    if len(d) > 400:
        keep = sorted(d.items(), key=lambda kv: int(kv[1].get("ts") or 0))[-400:]
        d = dict(keep)
    _save_cache(d)


def worst(states: dict[str, str]) -> str:
    """汇总成一句话用的等级：有坏就坏，有挑战就挑战，全好才是好。"""
    vals = [v for v in states.values() if v]
    if not vals:
        return "unreachable"
    if any(v in BAD for v in vals):
        return "region_blocked" if "region_blocked" in vals else \
               ("tls_blocked" if "tls_blocked" in vals else "unreachable")
    if "rate_limited" in vals:
        return "rate_limited"
    if "challenge" in vals:
        return "challenge"
    return "ok"


def ready(states: dict[str, str]) -> bool:
    """所有被探的服务都是 ok 才算「可安全使用」。"""
    return bool(states) and all(v == "ok" for v in states.values())
