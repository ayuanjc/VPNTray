"""订阅下载 / 解析 / 规范化。

支持 Clash / mihomo 兼容 YAML 订阅（本机订阅即为该格式）。
下载优先直连（订阅域名在规则里是 DIRECT），失败再借本机其它代理端口重试，
避免「自己代理自己」的死循环。
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import socket
import tempfile
import threading
import time
from datetime import datetime
from typing import Any

import requests
import yaml

from . import sublinks
from .paths import SUB_CACHE, ensure_dirs

log = logging.getLogger("sub")

_LOCAL_PROXY_CANDIDATES = ("127.0.0.1:7891", "127.0.0.1:7897", "127.0.0.1:7890")


class SubscriptionError(RuntimeError):
    pass


# 机场常用「假节点」承载账号信息，不参与真实代理
INFO_MARKERS = (
    "剩余流量", "套餐到期", "到期时间", "流量重置", "距离下次",
    "官网", "群组", "订阅地址", "重置日", "有效期",
    # 机场的「软拒绝」占位节点：账号设备数超限 / 被限流时，订阅照样 HTTP 200，
    # 但 proxies 里只剩这一条连不通的假节点。不认它就会把好配置覆盖成 0 节点，
    # 用户看到的是「所有节点突然全挂」，日志里只有 authentication failed。
    "设备过多", "设备超限", "使用设备", "同时在线", "登录设备", "设备数",
    # 同一家机场换个 UA 又会回另一种假内容：实测同一个订阅在 ClashforWindows
    # 的 UA 下返回 3 个节点「不支持您的代理软件 / 请换用支持的代理软件 / 官网地址」。
    # 不认这些词，UA 协商就会「降级成功」—— 比直接失败更糟，会把好配置覆盖成假节点。
    "不支持您的代理软件", "换用支持", "请换用", "官网地址",
)


def is_info_node(name: str) -> bool:
    return any(m in name for m in INFO_MARKERS)


_UNIT_GB = {"B": 1 / 1024**3, "KB": 1 / 1024**2, "MB": 1 / 1024, "GB": 1, "TB": 1024, "PB": 1024**2}
_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([KMGT]B|[KMGT])", re.I)
_DATE_RE = re.compile(r"(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})")
_FOREVER = ("长期", "永久", "不过期", "无限", "∞", "长期有效")


def parse_info(info: list[str] | None) -> dict[str, Any]:
    """把「剩余流量：121.45 GB」「套餐到期：2026-03-15」这类节点名解析成结构化信息。

    机场的花样很多（有的写「流量：100G/月 · 已用 12G」「距离下次重置还有 5 天」），
    这里只做宽松提取，拿不到就留空，绝不抛异常。
    """
    out: dict[str, Any] = {
        "traffic_left_gb": None,
        "traffic_total_gb": None,
        "traffic_text": "",
        "expire_text": "",
        "expire_ts": None,
        "days_left": None,
        "reset_text": "",
        "raw": list(info or []),
    }
    for raw in info or []:
        text = str(raw or "").strip()
        if not text:
            continue
        # 流量：抓「剩余/可用/流量」后面的第一条容量
        if any(k in text for k in ("剩余流量", "流量剩余", "剩余", "流量", "可用流量")):
            m = _NUM_RE.search(text)
            unit_gb = lambda u: _UNIT_GB.get(u.upper() if u.upper().endswith("B") else u.upper() + "B", 1)
            if m and out["traffic_left_gb"] is None and ("剩余" in text or "可用" in text):
                try:
                    out["traffic_left_gb"] = round(float(m.group(1)) * unit_gb(m.group(2)), 2)
                except (TypeError, ValueError):
                    pass
                out["traffic_text"] = text
            elif m and out["traffic_total_gb"] is None:
                try:
                    out["traffic_total_gb"] = round(float(m.group(1)) * unit_gb(m.group(2)), 2)
                except (TypeError, ValueError):
                    pass
                out["traffic_text"] = out["traffic_text"] or text
        # 到期
        if any(k in text for k in ("到期", "有效期", "过期")):
            out["expire_text"] = text
            if any(f in text for f in _FOREVER):
                out["expire_ts"] = 0          # 0 表示长期有效
                out["days_left"] = None
            else:
                m = _DATE_RE.search(text)
                if m:
                    try:
                        dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                        out["expire_ts"] = int(dt.timestamp())
                        out["days_left"] = (dt.date() - datetime.now().date()).days
                    except ValueError:
                        pass
        # 重置日
        if any(k in text for k in ("重置", "距离下次")):
            out["reset_text"] = text
    return out


def _finite(s: Any, cap: float = 1e15) -> float:
    """订阅头里的数值：拒绝 NaN / ±Inf / 负数 / 超范围。"""
    try:
        v = float(s)
    except (TypeError, ValueError):
        return 0.0
    if v != v or v in (float("inf"), float("-inf")) or v < 0 or v >= cap:
        return 0.0
    return v


def parse_userinfo(header: str | None) -> dict[str, Any]:
    """解析标准的 `subscription-userinfo: upload=1; download=2; total=3; expire=1700000000`。

    这个响应头几乎所有机场都带，拿它算余额比去翻假节点名准得多，
    而且只需读 header、不用下载整份配置。
    """
    out: dict[str, Any] = {}
    if not header:
        return out
    kv: dict[str, str] = {}
    for part in str(header).split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        kv[k.strip().lower()] = v.strip()
    total = _finite(kv.get("total"))
    used = _finite(kv.get("upload")) + _finite(kv.get("download"))
    if total > 0:
        out["traffic_total_gb"] = round(total / 1024 ** 3, 2)
        left = max(0.0, (total - used) / 1024 ** 3)
        out["traffic_left_gb"] = round(left, 2)
        out["traffic_text"] = f"剩余流量：{left:.2f} GB / 共 {out['traffic_total_gb']:.0f} GB"
    exp = int(_finite(kv.get("expire"), cap=4102444800))  # 2100-01-01 之前才算有效
    if exp > 0:
        try:
            dt = datetime.fromtimestamp(exp)
        except (OverflowError, OSError, ValueError):
            dt = None
        if dt is not None:
            out["expire_ts"] = exp
            out["expire_text"] = f"套餐到期：{dt:%Y-%m-%d}"
            out["days_left"] = (dt.date() - datetime.now().date()).days
    elif "expire" in kv and not (kv.get("expire") or "").strip().strip("0"):
        out["expire_ts"] = 0
        out["expire_text"] = "套餐到期：长期有效"
    return out


def fetch_userinfo(url: str, ua: str, local_port: int, timeout: int = 10) -> dict[str, Any]:
    """只取响应头里的流量/到期信息，不落盘、不解析配置。"""
    if not url:
        return {}
    for proxies in _proxies_candidates(local_port):
        try:
            # 只读响应头，不需要给它长超时；候选逐个试，单个卡住会把 UI 线程拖死
            r = requests.get(url, headers={"User-Agent": ua, "Accept": "*/*"},
                             proxies=proxies or None,
                             timeout=min(_MAX_NET_TIMEOUT, timeout), stream=True)
            try:
                hdr = r.headers.get("subscription-userinfo") or r.headers.get("Subscription-Userinfo")
            finally:
                r.close()
            info = parse_userinfo(hdr)
            if info:
                return info
        except Exception as e:  # noqa: BLE001
            log.debug("取 %s 流量信息失败: %s", url[:36], e)
    return {}


_CAND_TTL = 30.0
_cand_cache: dict[str, Any] = {"ts": 0.0, "port": None, "out": None}


def _proxies_candidates(local_port: int) -> list[dict[str, str]]:
    """可用的代理列表，直连排第一。

    每个候选都要 socket 探测一次，全都不通时一轮就是 1.6 秒 —— 而刷新订阅
    信息会连续调用，全卡在 UI 线程上。所以：本机回环探测超时压到 0.15s，
    并且结果缓存 30 秒（端口开没开不会一秒一变）。
    """
    now = time.time()
    c = _cand_cache
    if c["out"] is not None and c["port"] == local_port and (now - c["ts"]) < _CAND_TTL:
        return [dict(d) for d in c["out"]]

    out: list[dict[str, str]] = [{}]
    seen: set[str] = set()
    for a in (f"127.0.0.1:{local_port}", *_LOCAL_PROXY_CANDIDATES):
        host, _, port = a.partition(":")
        try:
            with socket.create_connection((host, int(port)), timeout=0.15):
                pass
        except (OSError, ValueError):
            continue
        url = f"http://{a}"
        if url in seen:
            continue
        seen.add(url)
        out.append({"http_proxy": url, "https_proxy": url})

    c.update(ts=now, port=local_port, out=[dict(d) for d in out])
    return out


def fetch(url: str, ua: str, local_port: int, timeout: int = 25) -> bytes:
    headers = {
        "User-Agent": ua,
        "Accept": "*/*",
        "Cache-Control": "no-cache",
    }
    last: Exception | None = None
    for prox in _proxies_candidates(local_port):
        try:
            with requests.Session() as s:
                s.trust_env = False  # 不读环境变量里的系统代理
                s.proxies.update(prox)
                # 单次读写上限 15 秒：total 传进来的 25 秒是「整包」预算，但 requests
                # 的 timeout 是单次 socket 操作，放大到 25 秒在断流节点上等于白等。
                with s.get(url, headers=headers,
                           timeout=min(_MAX_NET_TIMEOUT, timeout), stream=True) as r:
                    if r.status_code != 200:
                        raise SubscriptionError(f"HTTP {r.status_code}")
                    # 以前只在 parse() 里检查上限，但那时整包已经读进内存了：
                    # 一个 800MB 的订阅能先把机器拖死。边读边卡。
                    limit = MAX_SUB_BYTES
                    declared = r.headers.get("Content-Length") or ""
                    if declared.isdigit() and int(declared) > limit:
                        raise SubscriptionError(
                            f"订阅过大：{int(declared) / 1024 / 1024:.1f} MB")
                    buf = bytearray()
                    for chunk in r.iter_content(65536):
                        if not chunk:
                            continue
                        buf += chunk
                        if len(buf) > limit:
                            raise SubscriptionError(
                                f"订阅过大：超过 {limit // 1024 // 1024} MB")
                    content = bytes(buf)
            if len(content) < 64:
                raise SubscriptionError(
                    f"订阅没返回内容（{len(content)} 字节）——链接可能已失效或被机场限流，换一条订阅再更新")
            via = prox.get("http_proxy") or "direct"
            log.info("订阅下载成功 via %s, %d bytes", via, len(content))
            return content
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("订阅下载失败 via %s: %s", prox.get("http_proxy") or "direct", e)
    raise SubscriptionError(f"订阅下载失败: {last}")


# 机场按 UA 决定回什么格式：写 clash.meta 多半给 YAML，写 v2rayN 给 base64 链接列表，
# 写浏览器就给网页。用户自己的 sub_ua 优先，解析失败再按这张表换着试。
UA_CANDIDATES = ("clash.meta", "v2rayN/6.31", "ClashforWindows/0.20.39")

# 只有「格式不对」才值得换 UA；HTTP 4xx / 超时换 UA 只是白等
# 只有「格式不对」才值得换 UA。特别注意**没有**「没有可用节点」「占位节点」：
# 那两种是账号级软拒绝，换 UA 只会拿到另一种形式的假内容（实测：clash.meta 报
# 设备过多 → 换成 ClashforWindows 拿到「不支持您的代理软件」三个假节点后"成功"）。
_UA_RETRY_HINTS = ("不是 YAML", "是网页不是订阅", "分享链接格式", "proxy-groups",
                   "不是字典", "解析失败")


def _ua_order(ua: str) -> list[str]:
    out: list[str] = []
    for u in (ua, *UA_CANDIDATES):
        u = (u or "").strip()
        if u and u not in out:
            out.append(u)
    return out


def _retry_with_ua(err: Exception) -> bool:
    msg = str(err)
    return any(h in msg for h in _UA_RETRY_HINTS)


def fetch_and_parse(url: str, ua: str = "clash.meta", local_port: int = 7891,
                    timeout: int = 25) -> tuple[bytes, dict[str, Any], str]:
    """下载 + 解析，UA 不对就换一个再试。

    返回 (原始字节, 解析结果, 真正成功的 UA)。代价是最多多花两轮请求，
    换来的是「这家机场只认 v2rayN」的情况直接能用，而不是甩用户一脸 YAML 报错。
    """
    tried: list[str] = []
    ordered = _ua_order(ua)
    for i, candidate in enumerate(ordered):
        try:
            raw = fetch(url, candidate, local_port, timeout)
            return raw, parse(raw), candidate
        except SubscriptionError as e:
            tried.append(f"{candidate}: {e}")
            if not _retry_with_ua(e) or i == len(ordered) - 1:
                break
            log.info("订阅用 UA %s 解析失败（%s），换下一个 UA 重试", candidate, e)
    raise SubscriptionError("；".join(tried)[:600])


def _maybe_base64(text: str) -> str:
    """有些机场给的是 base64 编码的节点列表。

    base64 至少四种变体：标准/URL-safe、带/不带 = padding。以前只认「长度能被 4
    整除」的标准串，URL-safe（- _ 代替 + /）和去掉 padding 的会被原样丢给 YAML，
    于是用户只看到「订阅内容不是 YAML 字典」。这里先归一化再解。
    """
    s = text.strip()
    if "proxies:" in s:
        return s
    compact = "".join(s.split())
    if len(compact) < 32:
        return s
    compact = compact.replace("-", "+").replace("_", "/").rstrip("=")
    try:
        raw = base64.b64decode(compact + "=" * (-len(compact) % 4), validate=False)
    except Exception:  # noqa: BLE001
        return s
    if not raw:
        return s
    # 解出来必须是文本；图片/加密串解出来是乱码，直接当「不是 base64」放回去
    try:
        dec = raw.decode("utf-8")
    except UnicodeDecodeError:
        dec = raw.decode("gb18030", "ignore")
    return dec if ("proxies:" in dec or "://" in dec) else s


MAX_SUB_BYTES = 8 * 1024 * 1024   # 订阅体量上限，防止恶意/异常订阅吃爆内存
_MAX_NET_TIMEOUT = 15.0           # 单次网络操作的上限，断流节点不能把刷新挂住
MAX_RULES = 20000


def _decode_sub(content: bytes) -> str:
    """按 BOM → utf-8 → gb18030 的顺序解码订阅正文。

    以前一律 utf-8 errors="ignore"：GBK 订阅里每个中文字符都会变成 U+FFFD，
    节点名被污染后去重、规则匹配全部错位，用户看到的是「配置全是问号」。
    """
    if content.startswith(b"\xef\xbb\xbf"):
        return content[3:].decode("utf-8", "ignore")
    for enc in ("utf-8", "gb18030"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return content.decode("utf-8", "ignore")


def parse(content: bytes) -> dict[str, Any]:
    if len(content) > MAX_SUB_BYTES:
        raise SubscriptionError(f"订阅过大：{len(content) / 1024 / 1024:.1f} MB")
    text = _maybe_base64(_decode_sub(content))
    if len(text) > MAX_SUB_BYTES:
        # base64 解出来的可能比原始体还大，解码后再卡一次
        raise SubscriptionError(f"订阅过大：解码后 {len(text) / 1024 / 1024:.1f} MB")

    # 机场在「订阅到期 / 链接失效 / 需要换客户端 UA」时照样回 200，正文是一个网页。
    # 以前这种内容掉进 yaml.safe_load 只会得到「订阅内容不是 YAML 字典」，
    # 用户完全不知道发生了什么。
    head = text.lstrip()[:400].lower()
    if head.startswith("<") or "<html" in head or "<!doctype html" in head:
        raise SubscriptionError(
            "机场返回的是网页不是订阅 —— 多半是订阅到期、链接失效，"
            "或者这个链接只认某个客户端的 UA。先换一条订阅试试；"
            "要在设置里把 sub_ua 改成 v2rayN/6.31 也可以再拉一次")

    # 第二大类：分享链接格式（base64 过或明文），v2rayN / Shadowrocket / NekoBox 那半个世界
    if sublinks.is_link_sub(text):
        cfg = sublinks.parse_sub(text)
        if not cfg["proxies"]:
            raise SubscriptionError(
                "订阅是分享链接格式，但没有一条能解析：%s"
                % ("；".join(cfg.get("_links_bad") or [])[:200] or "空订阅"))
        # 分享链接格式同样会被软拒绝：实测某条订阅回 688 字节，三条链接的备注分别是
        # 「使用的设备过多」「请去官网获取新订阅链接」。不过滤的话这 3 个假节点会进
        # 配置，界面看着「有 3 个节点」，其实一个都不通。
        real = [p for p in cfg["proxies"] if not is_info_node(str(p.get("name") or ""))]
        if not real:
            raise SubscriptionError(
                "订阅是分享链接格式，但里面全是占位节点（%s）—— 多半是设备数超限/账号被"
                "限流，先关掉其它客户端（或其它设备上的同账号）再更新"
                % "、".join(str(p.get("name") or "") for p in cfg["proxies"])[:200])
        cfg["proxies"] = real
        return cfg

    try:
        cfg = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError) as e:
        raise SubscriptionError(f"YAML 解析失败: {e}") from e
    except MemoryError as e:
        # 别名炸弹（&a [*a,*a,...]）展开是纯内存爆炸，safe_load 挡不住，只能兜住异常
        raise SubscriptionError("订阅内容疑似 YAML 别名炸弹，已拒绝解析") from e
    if not isinstance(cfg, dict):
        raise SubscriptionError("订阅内容不是 YAML 字典")
    # proxies 允许为空：proxy-providers 形态的订阅本来就没有内联节点，
    # 「有没有节点」交给 normalize 判断（那里能给出更准确的「没有可用节点」）。
    if cfg.get("proxies") is None:
        cfg["proxies"] = []
    if not isinstance(cfg.get("proxies"), list):
        raise SubscriptionError("订阅的 proxies 不是列表")
    # 市面上有一半的机场不给 proxy-groups（只给 proxies + rules，甚至只给 proxies）：
    # 组本来就是 configgen 按地区和场景重建的，这里强行要求等于把可用订阅判死。
    if not isinstance(cfg.get("proxy-groups"), list):
        cfg["proxy-groups"] = []
    # proxies 全空是合法的（proxy-providers 形态），但「有 proxies 却全是占位节点」
    # 一定是机场在软拒绝：设备数超限、被限流、套餐到期。这时后面的 save_cache
    # 会把这份垃圾内容当成新订阅存下来，必须在这里拦掉。
    inline = cfg["proxies"]
    if inline:
        real = [p for p in inline
                if isinstance(p, dict) and isinstance(p.get("name"), str)
                and not is_info_node(p["name"])]
        if not real:
            names = [p["name"] for p in inline
                     if isinstance(p, dict) and isinstance(p.get("name"), str)]
            raise SubscriptionError(
                "订阅里没有可用节点，机场返回：%s —— 多半是设备数超限/账号被限流，"
                "先关掉其它客户端（或其它设备上的同账号）再更新"
                % ("、".join(names[:3]) or "（空）"))
    return cfg


def normalize(cfg: dict[str, Any]) -> dict[str, Any]:
    """只保留我们需要的部分，并做一致性修补。

    机场常把「剩余流量：xxx」这类假节点塞进 proxies 里用于展示，
    它们会被优先选中导致上不了网，这里统一剔除并单独返回。
    """
    raw_proxies: list[dict[str, Any]] = []
    for p in cfg.get("proxies") or []:
        if not isinstance(p, dict):
            continue                      # 畸形订阅里会混进字符串/数字
        name = p.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        raw_proxies.append(p)
    info = [p["name"] for p in raw_proxies if is_info_node(p["name"])]
    if not any(not is_info_node(p["name"]) for p in raw_proxies):
        # parse 已经拦了「全是占位」的情况，这里再兜一次缓存/直调路径：
        # 0 个真节点写进配置等于把用户网络一键关掉。
        raise SubscriptionError(
            "订阅里没有可用节点（机场可能限流、设备数超限或套餐到期）：%s"
            % ("、".join(info[:3]) or "空订阅"))

    # 同名节点会让 mihomo 直接拒绝加载（proxy name duplicated），必须去重
    proxies: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for p in raw_proxies:
        n = p["name"]
        if is_info_node(n) or n in seen_names:
            continue
        if not all(k in p for k in ("type", "server", "port")):
            log.warning("丢弃字段不全的节点：%s", n)
            continue
        try:
            p = {**p, "port": int(p["port"])}
        except (TypeError, ValueError):
            log.warning("丢弃端口非法的节点：%s", n)
            continue
        if not (0 < p["port"] < 65536):
            continue
        seen_names.add(n)
        proxies.append(p)

    names = seen_names

    specials = {"DIRECT", "REJECT", "PASS", "GLOBAL"}
    groups: list[dict[str, Any]] = []
    seen_groups: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for g in cfg.get("proxy-groups") or []:
        if not isinstance(g, dict):
            continue
        gname = g.get("name")
        if not isinstance(gname, str) or not gname.strip() or gname in seen_groups:
            continue
        seen_groups.add(gname)
        candidates.append(dict(g))

    # 反复剔除「成员全被过滤掉」的组：空 proxies 的组 mihomo 直接拒绝加载，
    # 一个空组就能让整份配置起不来。多轮是因为剔除某个组之后，原本引用它的
    # 兄弟组可能跟着变空（循环引用链），一轮清不干净。
    while True:
        alive = {g["name"] for g in candidates}
        kept: list[dict[str, Any]] = []
        for g in candidates:
            gname = g["name"]
            members: list[str] = []
            for n in g.get("proxies") or []:
                if not isinstance(n, str):
                    continue
                if n == gname or n in members:   # 组把自己列为成员 → mihomo 报 loop
                    continue
                if n in names or n in alive or n in specials:
                    members.append(n)
            g["proxies"] = members
            if members:
                kept.append(g)
            else:
                log.warning("丢弃没有可用成员的策略组：%s", gname)
        if len(kept) == len(candidates):
            break
        candidates = kept
    groups = candidates
    if not groups:
        raise SubscriptionError("订阅里的策略组全部不可用（成员都被过滤掉了）")

    # 规则：strip 后过滤，限长限量；MATCH 由我们自己拼，订阅里的一律丢掉
    valid_policy = {g["name"] for g in groups} | names | specials
    main_group = groups[0]["name"]
    rules: list[str] = []
    fixed_policy = 0
    for r in cfg.get("rules") or []:
        if not isinstance(r, str):
            continue
        r = r.strip()
        if not r or r.upper().startswith("MATCH"):
            continue
        parts = r.split(",")
        if len(parts) >= 2:
            policy = parts[-1].strip()
            if policy and policy not in valid_policy:
                # 悬空策略组名：规则指向一个不存在的组，mihomo 会整份拒绝加载；
                # 丢规则又会让流量漏走，所以改指主组（用户仍可在界面上切换）。
                parts[-1] = main_group
                r = ",".join(parts)
                fixed_policy += 1
        rules.append(r[:512])
        if len(rules) >= MAX_RULES:
            log.warning("订阅规则超过 %d 条，已截断", MAX_RULES)
            break
    if fixed_policy:
        log.warning("修正 %d 条指向不存在策略组的规则，已改指主组 %s",
                    fixed_policy, main_group)

    dns = cfg.get("dns") if isinstance(cfg.get("dns"), dict) else {}

    return {
        "proxies": proxies,
        "proxy-groups": groups,
        "rules": rules,
        "dns": dns,
        "info": info,
        "extra": {
            k: v
            for k, v in cfg.items()
            if k not in {"proxies", "proxy-groups", "rules", "dns"}
        },
    }


_cache_lock = threading.Lock()   # 进程内串行化：两个刷新线程同时写会踩同一个临时文件


def save_cache(raw: bytes, content: dict[str, Any]) -> str:
    """原子写订阅缓存，返回原始内容的 sha256。

    以前写失败只 log 一行就照样返回哈希，上层把哈希当成「缓存已更新」，
    于是下次启动读到的是旧缓存、界面显示的却是新订阅 —— 静默不一致。
    现在写失败直接抛，调用方必须知道缓存没写成。
    """
    ensure_dirs()
    digest = hashlib.sha256(raw).hexdigest()
    with _cache_lock:
        fd = -1
        tmp = ""
        try:
            # mkstemp 拿唯一临时名 + 0600 权限；固定名 .tmp 在多实例下会互相覆盖
            fd, tmp = tempfile.mkstemp(prefix=SUB_CACHE.name + ".", suffix=".tmp",
                                       dir=str(SUB_CACHE.parent))
            with os.fdopen(fd, "wb") as f:
                fd = -1            # 已交给文件对象，别再手动 close
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, SUB_CACHE)
            tmp = ""
        except OSError as e:
            raise SubscriptionError(f"写入订阅缓存失败：{e}") from e
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
    return digest


def load_cache() -> dict[str, Any] | None:
    if not SUB_CACHE.exists():
        return None
    try:
        return parse(SUB_CACHE.read_bytes())
    except Exception as e:  # noqa: BLE001
        log.warning("缓存订阅解析失败: %s", e)
        return None
