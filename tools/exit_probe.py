"""AI 时代代理工具 - 第 0 周验证脚本。

目的：在写任何产品代码之前，先验证三个假设。

  假设 A：出口 IP 稳定性与 AI 服务可接受性显著相关
  假设 B：自动测速（url-test）在制造出口 IP 漂移
  假设 C：同一机场的多个节点经常共用同一个出口 IP（决定"同 IP 热切"有没有用武之地）

三个子命令：

  trace   只测当前出口（不切节点，零影响）
  scan    遍历全部节点，采出口 IP + 国家，按 IP 聚类       <- 验证假设 C
  watch   长时间采样当前出口，发现漂移                      <- 验证假设 A / B

用法：
  python tools/exit_probe.py trace
  python tools/exit_probe.py scan --yes --out data/exitmap.json
  python tools/exit_probe.py scan --yes --probe            # 顺带测三家 AI 服务的可接受性
  python tools/exit_probe.py watch --hours 24 --interval 5 --csv data/drift.csv

注意：scan 会真的切换代理节点，整个过程网络会抖动；结束后自动切回原节点。
      不加 --yes 只做预演（列出会测哪些节点，不切）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

CONSOLE = "http://127.0.0.1:7892"
PROXY = "http://127.0.0.1:7891"

# Cloudflare trace：一次请求同时给出出口 IP、国家、边缘节点，无鉴权、不带凭据。
# 三个服务各自的 trace 端点还能顺带证明"这个服务现在接不接受我"。
TRACE_URLS = {
    "cf": "https://www.cloudflare.com/cdn-cgi/trace",
    "openai": "https://chatgpt.com/cdn-cgi/trace",
    "anthropic": "https://claude.ai/cdn-cgi/trace",
}

# 机场用假节点承载账号信息，不参与代理，测了也没意义
INFO_MARKERS = ("剩余流量", "套餐到期", "到期时间", "流量重置", "距离下次",
                "官网", "群组", "订阅地址", "重置日", "有效期")

PROBES = {
    "openai": "https://chatgpt.com/cdn-cgi/trace",
    "anthropic": "https://claude.ai/cdn-cgi/trace",
    "gemini": "https://gemini.google.com/",
}


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# Windows 控制台默认 GBK，节点名里的国旗 emoji 会直接炸掉整个脚本（UnicodeEncodeError）。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _log(msg: str) -> None:
    print(f"[{_now()}] {msg}", flush=True)


def _is_info_node(name: str) -> bool:
    return any(m in name for m in INFO_MARKERS)


# ══════════ 与控制台 / 出口 打交道 ══════════

def state(console: str = CONSOLE, timeout: int = 8) -> dict[str, Any]:
    r = requests.get(f"{console}/api/state", timeout=timeout)
    r.raise_for_status()
    return r.json().get("state") or {}


def select_node(name: str, console: str = CONSOLE, timeout: int = 10) -> bool:
    r = requests.post(f"{console}/api/select", json={"name": name}, timeout=timeout)
    r.raise_for_status()
    return bool(r.json().get("ok"))


def wait_current(name: str, console: str = CONSOLE, timeout: float = 12.0) -> bool:
    """等控制台确认当前节点已经切过去。切节点是异步的，不能发完请求就测。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if state(console).get("current") == name:
                return True
        except requests.RequestException:
            pass
        time.sleep(0.3)
    return False


def http_get(url: str, proxy: str | None, timeout: float = 12.0) -> tuple[int | None, str, str]:
    """返回 (状态码, 响应体, 错误)。proxy=None 表示直连。"""
    proxies = {"http": proxy, "https": proxy} if proxy else {"http": None, "https": None}
    try:
        r = requests.get(url, proxies=proxies, timeout=timeout,
                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        return r.status_code, r.text[:4000], ""
    except requests.exceptions.SSLError as e:
        return None, "", f"SSLError: {str(e)[:160]}"
    except requests.exceptions.Timeout:
        return None, "", "timeout"
    except requests.exceptions.RequestException as e:
        return None, "", f"{type(e).__name__}: {str(e)[:160]}"


def parse_trace(text: str) -> dict[str, str]:
    """把 key=value 逐行解析成字典。"""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def exit_of(proxy: str = PROXY, url: str | None = None) -> dict[str, Any]:
    """测一次出口。返回 {ip, loc, colo, status, err}。"""
    code, body, err = http_get(url or TRACE_URLS["cf"], proxy)
    if code != 200:
        return {"ip": "", "loc": "", "colo": "", "status": code, "err": err or f"HTTP {code}"}
    t = parse_trace(body)
    return {"ip": t.get("ip", ""), "loc": t.get("loc", ""), "colo": t.get("colo", ""),
            "status": code, "err": ""}


def probe_services(proxy: str = PROXY) -> dict[str, str]:
    """对三家服务各打一枪，只判"接受/不接受"，不判账号状态。"""
    out: dict[str, str] = {}
    for svc, url in PROBES.items():
        code, body, err = http_get(url, proxy, timeout=10)
        if code is None:
            out[svc] = "unreachable" if "timeout" in err else "tls_blocked"
        elif code in (200, 204, 301, 302):
            out[svc] = "ok"
        elif code == 403:
            out[svc] = "challenge" if ("just a moment" in body.lower() or "cf-mitigated" in body.lower()) else "region_blocked"
        elif code == 429:
            out[svc] = "rate_limited"
        else:
            out[svc] = f"http_{code}"
    return out


# ══════════ 子命令 ══════════

def cmd_trace(args: argparse.Namespace) -> int:
    st = state(args.console)
    _log(f"当前节点: {st.get('current')}    模式: {st.get('mode')}")
    r = exit_of(args.proxy)
    if r["ip"]:
        _log(f"出口 IP={r['ip']}  loc={r['loc']}  colo={r['colo']}")
    else:
        _log(f"出口测不出来: {r['err']}")
    if args.probe:
        for svc, s in probe_services(args.proxy).items():
            _log(f"  {svc:10} {s}")
    return 0 if r["ip"] else 1


def cmd_scan(args: argparse.Namespace) -> int:
    st = state(args.console)
    # state.nodes 是字典列表（name/region/cc/delay/type/purity…），不是字符串列表
    raw = st.get("nodes") or []
    nodes = [n["name"] for n in raw if isinstance(n, dict) and n.get("name")]
    nodes = [n for n in nodes if not _is_info_node(n)]
    if args.limit:
        nodes = nodes[: args.limit]
    origin = st.get("current") or ""
    _log(f"共 {len(nodes)} 个节点待测，当前节点: {origin}")

    if not args.yes:
        print("\n[预演] 下面这些节点会被依次切换（网络会抖动）。确认后加 --yes 真正执行：")
        for i, n in enumerate(nodes, 1):
            print(f"  {i:3}. {n}")
        print(f"\n预计耗时约 {len(nodes) * 1.2:.0f} 秒。")
        return 0

    exits: dict[str, dict[str, Any]] = {}
    failed: list[dict[str, str]] = []
    t0 = time.time()
    try:
        for i, node in enumerate(nodes, 1):
            if not select_node(node, args.console):
                failed.append({"node": node, "err": "select 返回失败"})
                continue
            if not wait_current(node, args.console):
                failed.append({"node": node, "err": "切换超时（控制台未确认）"})
                _log(f"  [{i}/{len(nodes)}] {node}  切换超时")
                continue
            r = exit_of(args.proxy)
            if not r["ip"]:
                failed.append({"node": node, "err": r["err"]})
                _log(f"  [{i}/{len(nodes)}] {node}  测不出出口: {r['err']}")
                continue
            e = exits.setdefault(r["ip"], {"ip": r["ip"], "loc": r["loc"], "colo": r["colo"],
                                           "nodes": [], "probe": {}})
            e["nodes"].append(node)
            if args.probe:
                e["probe"] = probe_services(args.proxy)
            _log(f"  [{i}/{len(nodes)}] {node}  -> {r['ip']} ({r['loc']})")
    except KeyboardInterrupt:
        _log("中断，正在恢复原节点…")
        raise SystemExit(130)
    finally:
        if origin:
            select_node(origin, args.console)
            wait_current(origin, args.console)
            _log(f"已切回原节点: {origin}")

    elapsed = time.time() - t0
    node_map = {n: ip for ip, e in exits.items() for n in e["nodes"]}
    shared = {ip: e for ip, e in exits.items() if len(e["nodes"]) > 1}

    print("\n" + "=" * 70)
    print(f"出口画像完成：{len(nodes)} 节点 / {len(exits)} 个不同出口 / 失败 {len(failed)} / {elapsed:.0f}s")
    print("=" * 70)
    print(f"\n假设 C（多节点共用出口 IP）：{'成立' if shared else '不成立'}")
    if shared:
        for ip, e in sorted(shared.items(), key=lambda kv: -len(kv[1]["nodes"])):
            print(f"  {ip:16} {e['loc']:3}  共 {len(e['nodes'])} 个节点")
            for n in e["nodes"]:
                print(f"      - {n}")
        avg = sum(len(e["nodes"]) for e in shared.values()) / len(shared)
        print(f"\n  共用组的平均规模：{avg:.1f} 个节点/入口 —— 决定「同 IP 热切」的实际价值")
    else:
        print("  每个节点都是独立出口 —— 「同 IP 热切」没有用武之地，粘性只能靠单节点锚定")

    if args.probe:
        print("\n服务可接受性（按出口）：")
        for ip, e in sorted(exits.items()):
            print(f"  {ip:16} {e['loc']:3}  " + "  ".join(f"{k}={v}" for k, v in e["probe"].items()))

    if failed:
        print(f"\n失败的节点（{len(failed)}）：")
        for f in failed[:20]:
            print(f"  - {f['node']}: {f['err']}")

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "built_at": int(time.time()), "console": args.console,
                   "proxy": args.proxy, "exits": exits, "node_map": node_map,
                   "failed": failed, "elapsed_s": round(elapsed, 1),
                   "hypothesis_c": bool(shared)}
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\n已写入 {out}")

    return 0


def cmd_watch(args: argparse.Namespace) -> int:
    """长时间采样当前出口。不切节点，只观察漂移。"""
    st = state(args.console)
    _log(f"开始采样：{args.hours} 小时 / 每 {args.interval} 分钟一次，当前节点 {st.get('current')}")
    end = time.time() + args.hours * 3600
    rows: list[dict[str, Any]] = []
    last_ip = ""
    drift = 0
    csv_path = Path(args.csv) if args.csv else None
    if csv_path:
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        if not csv_path.exists():
            csv_path.write_text("ts,node,ip,loc,colo,changed,openai,anthropic\n", encoding="utf-8")

    try:
        while time.time() < end:
            try:
                cur = state(args.console).get("current") or ""
            except requests.RequestException:
                cur = "?"
            r = exit_of(args.proxy)
            changed = bool(last_ip and r["ip"] and r["ip"] != last_ip)
            if changed:
                drift += 1
                _log(f"!! 出口漂移 #{drift}: {last_ip} -> {r['ip']}  (节点 {cur})")
            p = probe_services(args.proxy) if args.probe else {}
            row = {"ts": int(time.time()), "node": cur, "ip": r["ip"], "loc": r["loc"],
                   "colo": r["colo"], "changed": int(changed),
                   "openai": p.get("openai", ""), "anthropic": p.get("anthropic", "")}
            rows.append(row)
            _log(f"{cur}  {r['ip'] or '?'} ({r['loc']}) {'[漂移]' if changed else ''}")
            if csv_path:
                with csv_path.open("a", encoding="utf-8") as f:
                    f.write(f"{row['ts']},{cur},{row['ip']},{row['loc']},{row['colo']},"
                            f"{row['changed']},{row['openai']},{row['anthropic']}\n")
            last_ip = r["ip"] or last_ip
            time.sleep(max(5, args.interval * 60))
    except KeyboardInterrupt:
        _log("中断采样")

    ips = {r["ip"] for r in rows if r["ip"]}
    print("\n" + "=" * 70)
    print(f"采样 {len(rows)} 次，不同出口 IP {len(ips)} 个，漂移 {drift} 次")
    if rows:
        print(f"假设 B（存在漂移）：{'成立' if drift else '本窗口内未观察到漂移'}")
    print("=" * 70)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="AI 代理工具 - 第 0 周验证脚本")
    ap.add_argument("--console", default=CONSOLE, help=f"控制台地址（默认 {CONSOLE}）")
    ap.add_argument("--proxy", default=PROXY, help=f"混合代理地址（默认 {PROXY}）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("trace", help="只测当前出口（不切节点）")
    t.add_argument("--probe", action="store_true", help="同时测三家 AI 服务")

    s = sub.add_parser("scan", help="遍历节点，采出口 IP 并聚类（会切节点）")
    s.add_argument("--yes", action="store_true", help="确认真的切节点；不加只预演")
    s.add_argument("--probe", action="store_true", help="每个出口顺带测三家 AI 服务")
    s.add_argument("--limit", type=int, default=0, help="只测前 N 个节点")
    s.add_argument("--out", default="", help="结果 JSON 输出路径")

    w = sub.add_parser("watch", help="长时间采样当前出口，检测漂移")
    w.add_argument("--hours", type=float, default=1.0)
    w.add_argument("--interval", type=float, default=5.0, help="采样间隔（分钟）")
    w.add_argument("--csv", default="", help="逐条追加到这个 CSV")
    w.add_argument("--probe", action="store_true", help="每次顺带测服务可接受性")

    args = ap.parse_args(argv)
    return {"trace": cmd_trace, "scan": cmd_scan, "watch": cmd_watch}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
