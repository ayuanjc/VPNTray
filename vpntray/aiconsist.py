"""环境自洽：让「看起来在哪」和「实际在哪」不打架。

这一层不管连通性，也不管出口 IP —— 它只管一件事：**服务端从你这台机器上还能读到
什么别的东西**。IP 锁得再死，只要系统时区是 UTC+8、界面是中文、或者
ANTHROPIC_BASE_URL 指着一个第三方中转域名，前面三层都白做。

判断依据不是我的猜测，是这个仓库里已经踩过的坑：
  - disguise.py:101 tz_risk —— UTC+8 这一档**无论是否与节点一致**都危险，因为它直接
    指向中国/东南亚；而「节点在 JP、系统在 UTC+8」这种不一致比一致更可疑。
  - disguise.py:207 语言是 zh 时 24 分风险；disguise.py:212 装中文字体 20 分（但不
    建议卸载，改了别的软件全废）。
  - disguise.py:381 ANTHROPIC_BASE_URL 指向中转时，那个域名会进 Claude 的 system
    prompt，等于在每条对话里自报家门。

所以这里的输出不是「分数」，是一组**能点掉的条目**：每条都带 level、说明、修法、
以及一个可执行的 action 名。UI 只负责把 action 接到按钮上。
"""
from __future__ import annotations

import os
from typing import Any

from . import disguise

LEVELS = ("block", "warn", "info")
_LEVEL_WEIGHT = {"block": 40, "warn": 15, "info": 5}

# 各服务的官方域名。命中子域也算官方（api.anthropic.com / eu.api.openai.com）。
OFFICIAL_HOSTS: dict[str, tuple[str, ...]] = {
    "anthropic": ("anthropic.com", "claude.ai", "claude.com"),
    "openai": ("openai.com", "chatgpt.com", "oaistatic.com", "oaiusercontent.com"),
    "google-gemini": ("googleapis.com", "google.com", "gstatic.com", "googleusercontent.com"),
    "xai": ("x.ai",),
    "perplexity": ("perplexity.ai",),
    "cursor": ("cursor.com", "cursor.sh"),
}

# 各服务会用到的「换上游」环境变量名。有值且不是官方域名 = 走中转。
BASE_ENV: dict[str, tuple[str, ...]] = {
    "anthropic": ("ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL", "CLAUDE_CODE_BASE_URL"),
    "openai": ("OPENAI_BASE_URL", "OPENAI_API_BASE", "OPENAI_API_URL"),
    "google-gemini": ("GOOGLE_GEMINI_BASE_URL", "GEMINI_API_ENDPOINT"),
    "xai": ("XAI_BASE_URL",),
    "perplexity": ("PERPLEXITY_BASE_URL",),
    "cursor": ("CURSOR_BASE_URL",),
}

ACTION_LABEL = {
    "align_tz": "把系统时区对齐到出口国家",
    "restore_tz": "还原系统时区到改动前",
    "": "",
}


def _host(url: str) -> str:
    u = (url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "https://" + u
    try:
        from urllib.parse import urlsplit
        return (urlsplit(u).hostname or "").lower()
    except ValueError:
        return ""


def is_official(service: str, url: str) -> bool:
    """url 的主机是否属于该服务的官方域名。空 url 视为官方（没设就是没换）。"""
    host = _host(url)
    if not host:
        return True
    return any(host == d or host.endswith("." + d)
               for d in OFFICIAL_HOSTS.get(service, ()))


def read_base_url(service: str, env: dict[str, str] | None = None) -> dict[str, Any]:
    """找出这个服务被指向了哪个上游。env 可注入，测试不需要污染真实环境变量。"""
    e = env if env is not None else dict(os.environ)
    for key in BASE_ENV.get(service, ()):
        val = str(e.get(key) or "").strip()
        if val:
            return {"key": key, "url": val, "host": _host(val),
                    "official": is_official(service, val)}
    return {"key": "", "url": "", "host": "", "official": True}


def check(service: str = "anthropic", loc: str = "", *,
          fp: dict[str, Any] | None = None,
          env: dict[str, str] | None = None) -> dict[str, Any]:
    """出一份环境自洽清单。fp/env 都可注入 —— 这一层必须能在测试里跑。"""
    if fp is None:
        try:
            fp = disguise.read_fingerprint()
        except Exception:  # noqa: BLE001
            fp = {}
    loc = (loc or "").strip().upper()
    items: list[dict[str, Any]] = []

    # 1) 时区 vs 出口。
    # 这里不调 disguise.tz_risk()：它内部现读本机偏移，测试和离线评估注入不进不去。
    # 结论照抄 disguise.py:101 那条 —— UTC+8 无论是否一致都算风险。
    off = fp.get("offset")
    local_off = float(off) if isinstance(off, (int, float)) else disguise.local_offset_hours()
    node_off = disguise.tz_offset_hours(loc) if loc else None
    risky = False
    why = ""
    if loc and node_off is not None and local_off is not None:
        if loc in disguise.UTC8_CC:
            risky, why = True, (f"节点 {loc} 在 UTC+8 —— 中国/东南亚时区，Claude 眼里最可疑的一档")
        elif abs(node_off - local_off) >= 0.5:
            risky, why = True, (f"节点 {loc} 在 UTC{node_off:+g}，本机在 UTC{local_off:+g} "
                                f"—— 不一致本身就是暴露点")
        else:
            why = f"时区一致（都是 UTC{local_off:+g}），这一项不暴露"
    if loc and loc in disguise.UTC8_CC:
        items.append({"key": "tz", "level": "warn",
                      "title": f"出口在 {loc}（UTC+8）",
                      "msg": why or f"{loc} 属 UTC+8 地区，Claude 眼里最可疑的一档",
                      "fix": "换 US / JP / KR / EU 出口；本产品不建议把 AI 档案锁在 UTC+8 地区",
                      "action": ""})
    elif risky and why:
        items.append({"key": "tz", "level": "warn", "title": "系统时区与出口不一致",
                      "msg": why,
                      "fix": "点下面按钮把系统时区对齐到出口国家（可还原）",
                      "action": "align_tz"})
    elif loc and not risky:
        items.append({"key": "tz", "level": "info", "title": "时区与出口一致",
                      "msg": why or "这一项不暴露", "fix": "", "action": ""})
    # UTC+8 本身无论一致与否都要提醒（disguise.py:101 的结论）
    if local_off is not None and abs(local_off - 8) < 0.01 and not any(
            i["key"] == "tz" and i["level"] == "warn" for i in items):
        items.append({"key": "tz", "level": "warn", "title": "系统时区是 UTC+8",
                      "msg": "偏移 +8 小时，服务端一眼就能看出你在中国/东南亚时区",
                      "fix": "切到出口国时区，或在启动脚本里设 TZ（不影响整机）",
                      "action": "align_tz" if loc and loc not in disguise.UTC8_CC else ""})

    # 2) 语言
    lang = str(fp.get("locale") or "").lower()
    ui = str(fp.get("ui_culture") or "").lower()
    if lang.startswith("zh") or ui.startswith("zh"):
        items.append({"key": "lang", "level": "warn", "title": "系统语言是中文",
                      "msg": f"区域/界面语言 {fp.get('locale') or fp.get('ui_culture')}，"
                             f"浏览器与部分客户端会带出去",
                      "fix": "Windows 设置里加一个英文语言并置顶（不用删中文）",
                      "action": ""})
    else:
        items.append({"key": "lang", "level": "info", "title": "系统语言不是中文",
                      "msg": lang or ui or "未检测到中文", "fix": "", "action": ""})

    # 3) 字体
    cn_fonts = list(fp.get("cn_fonts") or [])
    if cn_fonts:
        items.append({"key": "fonts", "level": "info", "title": f"安装了中文字体（{len(cn_fonts)} 个）",
                      "msg": "浏览器指纹里能看到；但卸载会让别的软件排版崩掉",
                      "fix": "不建议动。用独立的浏览器配置或指纹隔离比卸字体划算",
                      "action": ""})

    # 4) 上游中转域名
    base = read_base_url(service, env)
    if not base["official"]:
        items.append({"key": "base_url", "level": "block",
                      "title": f"{base['key']} 指向中转：{base['host']}",
                      "msg": "走第三方中转时，那个域名会出现在请求里，部分客户端还会把它写进"
                             "system prompt —— 等于每条对话自报家门，且中转方能看到全部内容",
                      "fix": f"官方直连请清掉 {base['key']}；一定要用中转，就单独给它建一个"
                             f"档案，不要和官方账号混用",
                      "action": ""})
    elif base["url"]:
        items.append({"key": "base_url", "level": "info",
                      "title": f"{base['key']} 指向官方域名",
                      "msg": base["host"], "fix": "", "action": ""})

    return {"service": service, "loc": loc, "items": items,
            "score": _score(items), "ok": not any(i["level"] == "block" for i in items),
            "blocked": [i["title"] for i in items if i["level"] == "block"],
            "warnings": [i["title"] for i in items if i["level"] == "warn"]}


def _score(items: list[dict[str, Any]]) -> int:
    """0-100 的「环境自洽度」，只用来给 UI 一个进度感，不参与任何决策。"""
    penalty = sum(_LEVEL_WEIGHT.get(i.get("level") or "", 0) for i in items)
    return max(0, 100 - penalty)


def apply(action: str, loc: str = "") -> tuple[bool, str]:
    """执行一条修法。只有时区能自动改（且可还原），其它一律只给建议。"""
    if action == "align_tz":
        if not loc:
            return False, "不知道出口国家，无法对齐时区"
        if loc in disguise.UTC8_CC:
            return False, f"{loc} 本身就是 UTC+8，对齐过去没有任何意义 —— 请换出口"
        return disguise.set_timezone_for(loc)
    if action == "restore_tz":
        return disguise.restore_timezone()
    return False, f"没有可执行的动作：{action or '(空)'}"


def summary(res: dict[str, Any]) -> str:
    """一行结论，给简单视图用。"""
    if res.get("blocked"):
        return "先处理：" + "；".join(res["blocked"])
    if res.get("warnings"):
        return "可以继续，但建议修：" + "；".join(res["warnings"])
    return "环境自洽，没有明显破绽"
