# -*- coding: utf-8 -*-
"""对**独立内核实例**跑一轮出口画像，产出产品格式的 ai_exitmap.json。

为什么跑在独立实例上：主实例上 App 的健康验证/测速会抢同一个 selector，
两套流程交错切节点，测出来全是半切换窗口的噪声（实测 55/55 假失败）。

前置：python tools/exitmap_kernel.py start
用法：python tools/exitmap_scan.py [--settle 0.5] [--budget 900]
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from vpntray import ai_exitmap                      # noqa: E402
from vpntray.api import MihomoAPI                    # noqa: E402

SRC_DATA = Path(os.environ.get("VPNTRAY_DATA", "E:/VPNTray-2.5.7/data"))
CTL_PORT = 19091
SECRET = "exitmap"
MIXED = 17891
GROUP_TYPES = {"Selector", "URLTest", "Fallback", "LoadBalance", "Relay", "Direct", "Reject", "Compatible"}


def main_group(api: MihomoAPI) -> str:
    try:
        st = json.loads((SRC_DATA / "settings.json").read_text(encoding="utf-8"))
        g = str(st.get("main_group") or "")
        if g:
            return g
    except Exception:  # noqa: BLE001
        pass
    for name, info in api.proxies().items():
        if (info or {}).get("type") == "Selector":
            return name
    return "GLOBAL"


def main() -> int:
    settle = 0.5
    budget = 900
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a == "--settle":
            settle = float(argv[i + 1])
        if a == "--budget":
            budget = int(argv[i + 1])

    api = MihomoAPI(port=CTL_PORT, secret=SECRET)
    ver = api.version()
    if not ver:
        print(f"独立内核没起来：{CTL_PORT} 无响应。先跑 python tools/exitmap_kernel.py start")
        return 2
    group = main_group(api)
    proxies = api.proxies()
    info = proxies.get(group) or {}
    members = [m for m in (info.get("all") or [])]
    nodes = [m for m in members if (proxies.get(m) or {}).get("type") not in GROUP_TYPES]
    skipped = len(members) - len(nodes)
    print(f"内核 {ver.get('version')} · 组「{group}」成员 {len(members)} 个，"
          f"其中真节点 {len(nodes)} 个（跳过子组/直连 {skipped} 个）")

    def progress(done, total, node, ip=""):
        # ai_exitmap.build 回调是 (done, total, name, ip) 四参 —— 少一个就 TypeError
        print(f"  [{done}/{total}] {node} → {ip or '失败'}", flush=True)

    t0 = time.time()
    try:
        out = ai_exitmap.build(nodes, api, MIXED, group=group, budget_s=budget,
                               settle=settle, on_progress=progress)
    finally:
        # 扫描会改主组选择：恢复成扫描前那个
        before = info.get("now") or ""
        if before:
            try:
                api.select(group, before)
                print(f"已恢复原选择：{before}")
            except Exception as e:  # noqa: BLE001
                print(f"恢复原选择失败：{e}")

    out["version"] = ai_exitmap.VERSION
    exits = out.get("exits") or {}
    # 两处都写：运行实例的 data（2.5.7 那套）与源码的 data（
    # python run.pyw 起的新版本从这里读），目录不同但格式完全一样。
    for target in (SRC_DATA / "ai_exitmap.json",
                   Path(__file__).resolve().parent.parent / "data" / "ai_exitmap.json"):
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, target)
        print(f"已写入 {target}")

    print(f"\n耗时 {time.time() - t0:.0f}s · 节点 ok {out.get('nodes_ok')}/{out.get('nodes_total')} · "
          f"失败 {len(out.get('failed') or [])} · **不同出口 {len(exits)} 个**")
    rows = sorted(exits.values(), key=lambda e: -len(e.get("nodes") or []))
    for e in rows[:40]:
        print(f"  {e['ip']:<16} {e.get('loc', '?'):<3} {e.get('colo', ''):<4} "
              f"{len(e.get('nodes') or [])} 个节点")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
