"""把「分享链接格式」的订阅解析成 mihomo 节点。

机场订阅主流就两类：
1. Clash / mihomo YAML —— 前面 subscription.parse() 已经吃这个；
2. 一串分享链接（base64 编码过或明文）：ss:// vmess:// vless:// trojan://
   ssr:// hysteria2:// tuic:// socks5:// http://

第二类以前直接报「订阅内容不是 YAML 字典」，用户换一家机场就用不了 ——
而这恰恰是 v2rayN / Shadowrocket / NekoBox 那半个世界的通用格式。

这里只做纯函数解析，不联网、不落盘；坏行单独计数并给出原因，绝不让
一条畸形链接毁掉整份订阅（机场里混着各种手改过的节点）。
"""
from __future__ import annotations

import base64
import json
import logging
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

log = logging.getLogger("sub")

# 带这些前缀的行才算分享链接；detect() 用它判断整份订阅的形态
SCHEMES = ("ss", "ssr", "vmess", "vless", "trojan", "trojan-go",
           "hysteria", "hysteria2", "hy2", "tuic", "socks5", "socks", "http", "https")

# mihomo 认的类型名（trojan-go / hy2 这些别名要映射过去）
_TYPE_ALIAS = {"hy2": "hysteria2", "socks": "socks5", "trojan-go": "trojan"}


def is_link_sub(text: str) -> bool:
    """整份文本是不是「链接列表」形态。

    判据：去掉空行后，超过一半的行以 scheme:// 开头。只看第一行不行 ——
    有的机场会在最前面塞一行「# 更新时间」之类的注释。
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if not lines:
        return False
    hit = 0
    for ln in lines[:80]:
        if any(ln.startswith(s + "://") for s in SCHEMES):
            hit += 1
    return hit >= max(1, len(lines[:80]) // 2)


def _b64(s: str) -> str:
    """解 base64：机场给的串四种变体都会出现（URL-safe、缺 padding、带空格换行）。"""
    s = "".join(str(s).split()).replace("-", "+").replace("_", "/").rstrip("=")
    if not s:
        return ""
    try:
        raw = base64.b64decode(s + "=" * (-len(s) % 4), validate=False)
    except Exception:  # noqa: BLE001
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gb18030", "ignore")


def _b64json(s: str) -> dict:
    txt = _b64(s)
    if not txt.strip().startswith("{"):
        return {}
    try:
        obj = json.loads(txt)
    except json.JSONDecodeError:
        return {}
    return obj if isinstance(obj, dict) else {}


def _split(url: str) -> tuple[str, str, str, str, dict[str, str]]:
    """拆出 (scheme, userinfo, host, port, query)。

    vmess / ssr 走的是「整串 base64」，不能用 urlsplit（里面 + / = 会被当路径），
    调用方自己处理；这里只服务 vless / trojan / hy2 / tuic / socks5 这类标准形式。
    """
    u = urlsplit(url)
    scheme = u.scheme.lower()
    netloc = u.netloc
    if "@" in netloc:
        userinfo, _, hostport = netloc.rpartition("@")
    else:
        userinfo, hostport = "", netloc
    host, _, port = hostport.partition(":")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    # 键统一小写：真实链接里 allowInsecure / allowinsecure、serviceName / servicename
    # 两种写法都有人用，按原样取键会静默丢参数（表现为「证书校验没关」「grpc 名丢了」）
    q = {k.lower(): v[0] for k, v in parse_qs(u.query, keep_blank_values=True).items()}
    return scheme, unquote(userinfo), host, port, q


def _name(url: str, host: str, port: str) -> str:
    frag = urlsplit(url).fragment
    return unquote(frag).strip() or f"{host}:{port}"


def _num(v: Any, default: int = 0) -> int:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def _ss(url: str) -> dict | None:
    """ss:// 三种写法都要认（SIP002 / 旧版整串 base64 / 带 plugin）。"""
    body = url[len("ss://"):]
    frag = ""
    if "#" in body:
        body, _, frag = body.partition("#")
    query = ""
    if "?" in body:
        body, _, query = body.partition("?")
    q = {k.lower(): v[0] for k, v in parse_qs(query, keep_blank_values=True).items()}
    userinfo = host = port = password = cipher = ""
    if "@" in body:
        userinfo, _, hostport = body.rpartition("@")
        if ":" not in userinfo:
            userinfo = _b64(userinfo)          # SIP002：base64(method:password)
        cipher, _, password = userinfo.partition(":")
        # SIP002 允许写成 host:port/ （带路径分隔符），不清掉会把端口读成 "8388/"
        host, _, port = hostport.rstrip("/").partition(":")
    else:
        dec = _b64(body)                        # 旧版：整串 base64(method:pass@host:port)
        if "@" not in dec:
            return None
        cred, _, hostport = dec.rpartition("@")
        cipher, _, password = cred.partition(":")
        host, _, port = hostport.partition(":")
    if not host or not _num(port):
        return None
    p: dict[str, Any] = {
        "name": unquote(frag).strip() or f"{host}:{port}",
        "type": "ss", "server": host, "port": _num(port),
        "cipher": cipher or "aes-128-gcm", "password": password, "udp": True,
    }
    plugin = q.get("plugin") or ""
    if plugin:
        bits = [b for b in unquote(plugin).split(";") if b]
        kind, opts = bits[0], {}
        for b in bits[1:]:
            k, _, v = b.partition("=")
            opts[k.strip()] = v
        if kind.startswith("obfs"):
            p["plugin"] = "obfs"
            p["plugin-opts"] = {"mode": opts.get("obfs") or opts.get("mode") or "http",
                                **({"host": opts["obfs-host"]} if "obfs-host" in opts else {})}
        elif kind.startswith("v2ray"):
            p["plugin"] = "v2ray-plugin"
            p["plugin-opts"] = {"mode": opts.get("mode") or "websocket",
                                "tls": "tls" in opts,
                                **({"host": opts["host"]} if "host" in opts else {}),
                                **({"path": opts["path"]} if "path" in opts else {})}
        else:
            return None       # 不认识的插件：宁可丢这一个节点，也别让内核拒绝整份配置
    return p


def _ssr(url: str) -> dict | None:
    """ssr:// 是整串 base64：host:port:protocol:method:obfs:b64pass/?params"""
    dec = _b64(url[len("ssr://"):])
    if "/?" not in dec and "?" not in dec:
        return None
    main, _, query = dec.partition("/?") if "/?" in dec else dec.partition("?")
    parts = main.rsplit(":", 5)
    if len(parts) != 6:
        return None
    host, port, protocol, method, obfs, pass_b64 = parts
    q = {k: v[0] for k, v in parse_qs(query, keep_blank_values=True).items()}
    name = _b64(q.get("remarks", "")) or f"{host}:{port}"
    if not host or not _num(port):
        return None
    return {
        "name": name, "type": "ssr", "server": host, "port": _num(port),
        "cipher": method, "password": _b64(pass_b64), "protocol": protocol or "origin",
        "obfs": obfs or "plain", "udp": True,
        **({"protocol-param": _b64(q["protoparam"])} if q.get("protoparam") else {}),
        **({"obfs-param": _b64(q["obfsparam"])} if q.get("obfsparam") else {}),
    }


def _vmess(url: str) -> dict | None:
    obj = _b64json(url[len("vmess://"):])
    add, port = str(obj.get("add") or ""), _num(obj.get("port"))
    uid = str(obj.get("id") or "")
    if not add or not port or not uid:
        return None
    net = str(obj.get("net") or "tcp").lower()
    host = str(obj.get("host") or "")
    tls = str(obj.get("tls") or "").lower() in ("tls", "reality", "xtls")
    p: dict[str, Any] = {
        "name": str(obj.get("ps") or obj.get("remarks") or f"{add}:{port}"),
        "type": "vmess", "server": add, "port": port, "uuid": uid,
        "alterId": _num(obj.get("aid"), 0), "cipher": str(obj.get("scy") or "auto"),
        "udp": True, "tls": tls,
        **({"servername": str(obj.get("sni") or host)} if (obj.get("sni") or tls and host) else {}),
    }
    if net in ("ws", "httpupgrade"):
        p["network"] = net
        p["ws-opts"] = {"path": str(obj.get("path") or "/"),
                        **({"headers": {"Host": host}} if host else {})}
    elif net == "grpc":
        p["network"] = "grpc"
        p["grpc-opts"] = {"grpc-service-name": str(obj.get("path") or "")}
    elif net == "h2":
        p["network"] = "h2"
        p["h2-opts"] = {"path": str(obj.get("path") or "/"),
                        **({"host": [host]} if host else {})}
    elif net not in ("tcp", ""):
        p["network"] = net
    return p


def _vless(url: str) -> dict | None:
    scheme, userinfo, host, port, q = _split(url)
    if not host or not _num(port) or not userinfo:
        return None
    sec = (q.get("security") or "none").lower()
    net = (q.get("type") or "tcp").lower()
    p: dict[str, Any] = {
        "name": _name(url, host, port), "type": "vless", "server": host, "port": _num(port),
        "uuid": userinfo.split(":")[0], "udp": True, "tls": sec in ("tls", "reality", "xtls"),
    }
    if q.get("flow"):
        p["flow"] = q["flow"]
    if q.get("sni") or q.get("host"):
        p["servername"] = q.get("sni") or q.get("host")
    if sec == "reality":
        p["reality-opts"] = {"public-key": q.get("pbk", ""), "short-id": q.get("sid", "")}
        p["client-fingerprint"] = q.get("fp") or "chrome"
    elif q.get("fp"):
        p["client-fingerprint"] = q["fp"]
    if q.get("allowinsecure") and _truthy(q["allowinsecure"]) or _truthy(q.get("insecure", "")):
        p["skip-cert-verify"] = True
    if net in ("ws", "httpupgrade"):
        p["network"] = net
        p["ws-opts"] = {"path": q.get("path") or "/",
                        **({"headers": {"Host": q["host"]}} if q.get("host") else {})}
    elif net == "grpc":
        p["network"] = "grpc"
        p["grpc-opts"] = {"grpc-service-name": q.get("servicename") or q.get("path") or ""}
    elif net not in ("tcp", ""):
        p["network"] = net
    return p


def _trojan(url: str) -> dict | None:
    scheme, userinfo, host, port, q = _split(url)
    if not host or not _num(port) or not userinfo:
        return None
    p: dict[str, Any] = {
        "name": _name(url, host, port), "type": "trojan", "server": host,
        "port": _num(port), "password": userinfo, "udp": True,
    }
    if q.get("sni") or q.get("peer"):
        p["sni"] = q.get("sni") or q.get("peer")
    if _truthy(q.get("allowinsecure", "")) or _truthy(q.get("insecure", "")):
        p["skip-cert-verify"] = True
    net = (q.get("type") or "tcp").lower()
    if net == "ws":
        p["network"] = "ws"
        p["ws-opts"] = {"path": q.get("path") or "/",
                        **({"headers": {"Host": q["host"]}} if q.get("host") else {})}
    elif net == "grpc":
        p["network"] = "grpc"
        p["grpc-opts"] = {"grpc-service-name": q.get("servicename") or ""}
    return p


def _hy2(url: str) -> dict | None:
    scheme, userinfo, host, port, q = _split(url)
    if not host or not _num(port) or not userinfo:
        return None
    p: dict[str, Any] = {
        "name": _name(url, host, port), "type": "hysteria2", "server": host,
        "port": _num(port), "password": userinfo,
    }
    if q.get("sni"):
        p["sni"] = q["sni"]
    if _truthy(q.get("insecure", "")) or _truthy(q.get("allowinsecure", "")):
        p["skip-cert-verify"] = True
    if q.get("obfs"):
        p["obfs"] = q["obfs"]
        if q.get("obfs-password"):
            p["obfs-password"] = q["obfs-password"]
    return p


def _tuic(url: str) -> dict | None:
    scheme, userinfo, host, port, q = _split(url)
    if not host or not _num(port) or not userinfo:
        return None
    uuid, _, password = userinfo.partition(":")
    p: dict[str, Any] = {
        "name": _name(url, host, port), "type": "tuic", "server": host,
        "port": _num(port), "uuid": uuid, "password": password,
    }
    if q.get("sni"):
        p["sni"] = q["sni"]
    if q.get("alpn"):
        p["alpn"] = [a for a in q["alpn"].split(",") if a]
    if q.get("congestion_control"):
        p["congestion-controller"] = q["congestion_control"]
    if _truthy(q.get("allow_insecure", "")) or _truthy(q.get("insecure", "")):
        p["skip-cert-verify"] = True
    return p


def _plain_proxy(url: str) -> dict | None:
    """socks5:// / http:// —— 有些机场拿它们做中转入口。"""
    scheme, userinfo, host, port, _q = _split(url)
    if not host or not _num(port):
        return None
    kind = "socks5" if scheme.startswith("socks") else "http"
    p: dict[str, Any] = {"name": _name(url, host, port), "type": kind,
                        "server": host, "port": _num(port), "udp": True}
    if userinfo:
        user, _, pw = userinfo.partition(":")
        p["username"] = user
        if pw:
            p["password"] = pw
    return p


_HANDLERS = {
    "ss": _ss, "ssr": _ssr, "vmess": _vmess, "vless": _vless,
    "trojan": _trojan, "hysteria2": _hy2, "tuic": _tuic,
    "socks5": _plain_proxy, "http": _plain_proxy, "https": _plain_proxy,
}


def parse_links(text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """逐行解析分享链接，返回 (节点列表, 失败说明列表)。

    同名节点在这里就改成「名字 #2」：mihomo 遇到重名会拒绝加载整份配置，
    而机场里「香港 01」重复出现是常态。
    """
    out: list[dict[str, Any]] = []
    bad: list[str] = []
    seen: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("//"):
            continue
        scheme = line.split("://")[0].lower() if "://" in line else ""
        if scheme not in SCHEMES:
            continue
        kind = _TYPE_ALIAS.get(scheme, scheme)
        fn = _HANDLERS.get(kind)
        if fn is None:                      # hysteria(1) / trojan-go 之类的老格式
            bad.append(f"{scheme}：暂不支持这种链接")
            continue
        try:
            node = fn(line)
        except Exception as e:  # noqa: BLE001
            bad.append(f"{scheme}：{type(e).__name__}")
            continue
        if not node:
            bad.append(f"{scheme}：链接不完整")
            continue
        name = str(node.get("name") or "").strip() or f"节点 {len(out) + 1}"
        base, i = name, 2
        while name in seen:
            name = f"{base} #{i}"
            i += 1
        seen.add(name)
        node["name"] = name
        out.append(node)
    return out, bad


def parse_sub(text: str) -> dict[str, Any]:
    """把链接订阅包成与 YAML 订阅同形状的 dict，供 subscription.parse 直接接手。

    故意不给 proxy-groups / rules：组由 configgen 按地区重建，
    塞一份别人的组反而会和我们的规则打架。
    """
    proxies, bad = parse_links(text)
    if bad:
        log.info("分享链接订阅：%d 条解析成功，%d 条跳过（%s）",
                 len(proxies), len(bad), "；".join(bad[:4]))
    return {"proxies": proxies, "proxy-groups": [], "rules": [], "_links_bad": bad}
