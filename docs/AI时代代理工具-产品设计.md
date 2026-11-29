# AI 时代的代理工具 — 产品设计 v2

> 基础：VPNTray 1.3.1（提交 770c7d4）｜形态：**开源产品**（MIT，含赞赏码，零遥测）
> v2 变更（2026-11-28）：核心机制由「节点粘性」修正为 **「出口 IP 粘性」**——锁定的是 IP，同 IP 的不同节点可以随便切。这是用户拍板的关键决策，直接决定架构。

---

## 1. 结论先行

**一句话定位**

> 不做「能连上的代理」，做 **AI 账号的出口 IP 锚定器**：一个账号永远从同一个公网 IP 出去；节点可以换，IP 不能变。

**为什么「IP 粘性」而不是「节点粘性」**

这是 v2 最重要的修正。最初的方案是「锁定一个节点」，但换个角度看真正被服务端记录的东西：

> Claude / OpenAI 看到的是**出口公网 IP**，不是你的节点名。
> 同一个机场经常有多个节点共用同一台落地机 —— 换节点，IP 没变，风险为零。
> 这正好解决了「粘性」与「可用性」的天然矛盾：节点抖了，换一个**同 IP** 的兄弟节点，既不断流也不漂移。

所以产品要做的不是「把用户钉死在一个节点上」，而是：

1. 先把节点池按**出口 IP** 聚类，得出「IP 等价组」
2. 锁死档案的出口 IP
3. 允许在**同一 IP 组内**自由切换（透明、无感）
4. 跨 IP 切换必须显式解锁，并明确告知后果

**已经在代码里的证据**（既有实现，不是推测）

- `vpntray/configgen.py:342 _ai_group()`：AI 专用组，按地区剔除
  > 只把「不会被 OpenAI 拒绝」的地区放进 AI 组。香港节点延迟再低也过不去：api.openai.com 在握手阶段就被 RST，表现出来是 SSL EOF，而 google / github 全通 —— 所以必须按地区剔。
- `vpntray/hotspot.py:10-11`：OpenAI 封香港落地 IP 的实证记录
- `vpntray/hotspot.py:50 DEFAULT_BLOCK`：香港/澳门/中国大陆/俄罗斯/伊朗/朝鲜/古巴/叙利亚/白俄罗斯
- `vpntray/purity.py`：出口 IP 体检（trust_score、is_proxy/is_vpn/is_tor/is_abuser/is_crawler/is_bogon、is_hosting、is_residential、comp.type、机房名；分档 85/75/45）

**Claude 这条路，1.3.1 已经走到很深了**（`vpntray/disguise.py`，401 行）：

- `disguise.py:4`：Claude Code 会读取系统时区，用 **Unicode 隐写**把「时区 + 中转域名」编码进 system prompt
- `disguise.py:70`：UTC+8 地区时区这一项**洗不掉**，用 Claude 属于高危
- `disguise.py:105`：即使 IP 换了，Claude 那边看到的仍是 UTC+8 —— 照样危险
- `disguise.py:217-224`：**出口地区与系统时区不一致，反而更容易被判定为代理用户**（这条是反直觉的关键）
- `disguise.py:284`：一键把系统时区切到出口国家并记录原值可还原
- `disguise.py:356-382`：生成 `claude-safe.cmd` / `codex-safe.cmd`，注入 `HTTPS_PROXY`，并处理 `ANTHROPIC_BASE_URL`（用第三方中转时，中转域名会进 system prompt）
- `vpntray/aienv.py:36-42`：CLI 工具清单（claude / codex / ccr=Claude Code Router），逐个探针 `api.anthropic.com`

**结论**：AI 代理的门槛不是「IP 能不能连」，而是**「服务端把你识别成谁」**——IP、时区、语言、字体、中转域名，五件事必须互相自洽。1.3.1 已经解决了其中三件（地区、时区对齐、客户端环境），缺的是把它们**按账号组织起来**并**锚死 IP**。

---

## 2. 现有地基盘点

| 现有能力 | 位置 | 现状 | AI 版里的角色 |
|---|---|---|---|
| AI 专用策略组 | `configgen.py:342 _ai_group()` | 单组，全部 AI 流量共用一个出口 | 升级为**每档案一组**，组内按 IP 等价分簇 |
| 地区黑名单 | `hotspot.py:50 DEFAULT_BLOCK`（9 个地区） | 全局硬编码 | 扩展为「服务 × 地区」矩阵 |
| 地区偏好排序 | `hotspot.py:168 region_rank()` | 只用于排序显示 | 出口候选第一权重 |
| 出口 IP 体检 | `purity.py`（trust_score + 7 类标签 + 机房/住宅 + 分档 85/75/45） | 面向浏览器指纹/流媒体 | 出口候选第二权重 + 档案门限 |
| **时区对齐** | `disguise.py:284`（记录原值可还原） | 已实现 | 档案切换时自动跟随 |
| **UTC+8 高危判定** | `disguise.py:70-114` | 已实现 | 档案的地区硬约束 |
| **客户端启动器** | `disguise.py:356 make_launcher()` / `aienv.py:36` | 已实现 | 档案级「一键启动 Claude Code」 |
| **中转域名检查** | `disguise.py:381` `ANTHROPIC_BASE_URL` | 已实现 | 档案的环境一致性项 |
| 场景模块引擎 | `modules.py`（`kind: scene|rule`，`domains/rules/cidrs/exclude/prefer_regions/group{type,auto,auto_title,probe,interval,timeout}`，`MAX_DOMAINS=400`） | Steam/GitHub/OCR/Google 反重力 | 新增 `ai-services` 场景族 |
| 内置启动器表 | `modules.py:796 _LAUNCHERS`（key/title/icon/order/desc/**probe**/regions/domains/rules） | 已支持「自动子组按探测挑活」 | AI 场景照此形状加 |
| 关键通道守护 | `okxguard.py`（交易域名专线守护） | 交易类 | 同模式复制为「AI 会话守护」 |
| AI 工具接口 | `aiops.py`（40 工具，`/ai/v1/manifest`+`/ai/v1/call`） | 供外部 AI 客户端调 | 让 AI 自己查「我现在的出口可不可信」 |
| 订阅池轮换 | `app.py:2393 _loop_sub_pool` | 多订阅 | 多出口来源 |
| 健康探测 | `app.py:2168 _loop_health`（20s） | 只测通不通 | 升级为出口 IP 比对 + 服务可接受性 |

**关键判断**：内核、规则引擎、订阅、系统代理、托盘、Web 控制台**全部不用动**。新增的是「账号层 + 出口画像 + 服务探针」三块纯 Python。

---

## 3. 四层门槛

### 第一层：连通与地区（已解决）

故障：TLS RST / SSL EOF，而 google、github 全通 → 地区封禁，换地区（不是换延迟）。
现状：`DEFAULT_BLOCK` 硬编码 9 个地区。缺口：是全局表不是按服务的；用户节点命名不规范时 `region_rank` 认不出。

### 第二层：出口信誉（purity 已覆盖一半）

故障：能连上，但 403 / Cloudflare 挑战 / 强制手机验证。
变量：`is_hosting`（扣 30）、`is_proxy`(28)、`is_vpn`(22)、`is_tor`(45)、`is_abuser`(40)、`is_crawler`(15)、`is_residential`/ISP（加分）。
缺口：purity 回答「这个 IP 干不干净」，不回答「**这个服务现在接不接受它**」。92 分的住宅 IP 可能因国家被整段拉黑；60 分的机房 IP 可能够用。

### 第三层：出口一致性（全新，本产品的核心）

**故障模式**：
1. 会话中途 IP 漂移 → SSE 断流（对话断在半句）+ 强风控信号
2. 短时间跨大洲跳变 → 二次验证 / 封禁
3. 多账号共用出口 → A 号被封连带 B 号
4. 出口与注册地长期不一致

**为什么现有工具必然踩坑**：它们的组是 `select` / `url-test`。`url-test` 在抖动时自动切节点——**这正是风控最忌讳的行为**。用户为了「最优延迟」开着自动测速，等于主动制造漂移。

**产品含义**：AI 场景下「最快」是错误目标，「**不变**」才是正确目标。

### 第四层：环境自洽（disguise.py 已覆盖，需要接入档案）

服务端不只看 IP，还看：
- **系统时区**（Claude Code 把时区隐写进 system prompt；UTC+8 = 高危）
- **时区与出口国家是否匹配**（不匹配比不换更可疑，`disguise.py:217`）
- **语言 / 字体**（`disguise.py:150` 已检查字体目录）
- **中转域名**（`ANTHROPIC_BASE_URL` 指向第三方时，域名进 prompt，`disguise.py:381`）

**这一层是「一次设置，长期一致」的问题**——正是档案该管的东西。

---

## 4. 产品定义

### 4.1 三支柱

| 支柱 | 定义 | 可验证判据 |
|---|---|---|
| **可接受性** | 出口能被目标服务接受 | 服务层探针返回 `ok`，不是「TCP 通」 |
| **锚定** | 一个账号固定一个出口 **IP**，永不漂移 | 30 天内该档案出口 IP 变化次数 = 0（用户解锁的除外） |
| **自洽** | IP / 时区 / 语言 / 中转域名互相匹配 | 四项一致性检查全绿 |

### 4.2 核心对象：AI 档案（Profile）

```
Profile
├── id             slug（"gpt-main" / "claude-code"）
├── name           显示名
├── service        openai | anthropic | google-gemini | xai | perplexity | cursor | custom
├── enabled
├── locked_ip      ★ 锚定的出口公网 IP（永久锁，显式解锁才能改）
├── locked_at      锁定时间
├── bind_group     自动生成的 mihomo select 组名 "AI-<id>"
├── bind_node      当前使用的节点（可在同 IP 组内自由变）
├── ip_pool        ★ 同 IP 等价节点列表（可无缝切换的兄弟节点）
├── purity_floor   出口纯净度下限（默认 60）
├── region_allow / region_deny
├── tz_follow      是否跟随出口国家自动对齐系统时区（复用 disguise.py:284）
├── launcher       可选：生成 claude-safe.cmd / codex-safe.cmd（复用 disguise.py:356）
├── last_probe     {openai: {state, ts}, anthropic: {...}}
├── last_exit_ip / last_exit_at
└── drift_log      最近 20 条 IP 变化（ts / from / to / node / 原因）
```

### 4.3 与现有工具的差异

| 工具 | 管什么 | 缺什么 |
|---|---|---|
| Clash Verge / mihomo GUI | 节点与规则 | 没有账号，没有 IP 锚定，自动测速主动制造漂移 |
| Surge | 策略组与模块 | 同上，且无出口信誉体检 |
| 商业住宅代理（Oxylabs/Bright Data） | 卖 IP | 不管本地分流与会话稳定性，按流量计费昂贵 |
| 指纹浏览器（AdsPower/Multilogin） | 管浏览器指纹 | 不管网络出口，且贵 |
| **本产品** | **IP 锚定 + 同 IP 节点热切 + 四层探针 + 环境自洽** | —— |

差异化不在「更多节点」，在「**同一个 IP 一直用，节点坏了就在同 IP 里换**」。这也是反向的：别的工具都在追求更快地切换。

---

## 5. 功能矩阵（P0 全做，已拍板）

### P0 — 让「账号锚定 IP」成立

| # | 功能 | 验收标准 |
|---|---|---|
| P0-1 | **出口画像**：遍历节点池，逐个测出口 IP + 国家 + ASN，按 IP 聚类成「IP 等价组」 | `data/ai_exitmap.json` 生成；同 IP 多节点正确归组 |
| P0-2 | **档案 CRUD**，`data/ai_accounts.json`，含 locked_ip / ip_pool | 建 3 档，重启存活 |
| P0-3 | **一档一组**：`AI-<id>` select 组，成员 = 通过 purity_floor + 地区 + **属于 locked_ip** 的节点 | `config.yaml` 出现该组，规则命中 |
| P0-4 | **永久锁**：locked_ip 一旦设定不可自动改；切换节点时校验 `exitmap[node] == locked_ip` | 切同 IP 节点成功且无提示；切异 IP 节点被拒并说明原因 |
| P0-5 | **同 IP 热切**：节点抖动时自动在同 IP 组内切换（这才是可用性方案） | 杀掉当前节点，30s 内切到同 IP 兄弟节点，出口 IP 不变 |
| P0-6 | **漂移告警**：`_loop_health` 每轮比对实际出口 IP 与 locked_ip | 手动解锁换 IP 后 20s 内告警 + 记入 drift_log |
| P0-7 | **服务层探针（五态）**：`ok / region_blocked / challenge / rate_limited / unreachable`，10 分钟一轮，用户可改 | 香港节点对 openai = region_blocked，复现 1.3.1 注释现象 |
| P0-8 | **环境自洽检查**：时区 vs 出口国家、语言、字体、`ANTHROPIC_BASE_URL` 中转域名 | 四项全绿才显示「可安全使用」 |
| P0-9 | **双视图 UI** | 见 §6 |
| P0-10 | 状态 API：`/api/ai_profiles`（GET/POST/PUT/DELETE）、`/api/ai_exitmap`（GET/POST 重建）、`/api/ai_probe` | 前端双视图全部数据来自这些路由 |

### P1

| # | 功能 |
|---|---|
| P1-1 | **归档端口隔离**：每档案独立 mixed-port（7930+），浏览器/Cursor 各走各的口子 |
| P1-2 | **AI Key 池**：`data/ai_keys.json`，复用 `settings.py:25 SECRET_KEYS` 的 DPAPI（`dpapi:v1:`） |
| P1-3 | **一键诊断**：五层结论（DNS/TCP/TLS/HTTP/账号-环境），每层一句人话 + 一个动作 |
| P1-4 | **被动学习**：读 mihomo `/connections` 归因真实流量，补充探针、发现新域名 |
| P1-5 | **流量计量**：按档案统计上下行（机场流量预算） |
| P1-6 | **域名自动发现**：`oaistatic`/`oaiusercontent`/`anthropic` 等动态域自动补规则 |

### P2

| # | 功能 |
|---|---|
| P2-1 | 档案导出/导入（**不含 key**），团队共享出口配置 |
| P2-2 | 出口择优（bandit，按历史成功率而非延迟） |
| P2-3 | 与 `disguise.py` 合并：UA/时区/语言/WebRTC 全项指纹一致性 |
| P2-4 | 出口池全被拒时明确降级提示（不静默重试） |

---

## 6. 双视图设计

用户要求「简单版本 + 专业版本」，软件本身也要「简单视图 / 专业视图」两套。

### 简单视图（默认）

每个档案一张卡，只回答三个问题：**能不能用、IP 变没变、能不能换**。

```
┌─────────────────────────────────────┐
│ 🟢 ChatGPT 主号            已锁定   │
│    出口 🇯🇵 日本 · 67.159.48.***     │
│    可用性 ●●●●○   时区 ✓  环境 ✓    │
│    [ 换个同 IP 节点 ]  [ 诊断 ]      │
└─────────────────────────────────────┘
```

- 灯：绿（ok）/ 黄（challenge 或 rate_limited）/ 红（region_blocked / unreachable）
- 「换个同 IP 节点」按钮只在 ip_pool 有 ≥2 个节点时出现
- 大字号「解锁换出口」藏在「更多」里，二次确认并显示后果（「Claude 会看到新 IP，可能触发验证」）

### 专业视图

表格 + 三个可展开面板：

1. **档案表**：档案 / 服务 / 出口 IP / ASN / 机房or住宅 / purity / 四项探针 / 时区一致 / 锁定时间 / 30天漂移次数
2. **出口画像表**：IP → 国家 / ASN / purity / 所属节点列表 / 各服务五态（这张表是「同 IP 热切」的依据）
3. **探针日志**：时间线，可筛服务与状态，含原始 HTTP 状态码与 trace 内容

视图切换存 settings（`ai_view: "simple" | "pro"|），默认 simple。

---

## 7. 技术架构

### 7.1 新增/改动清单

```
vpntray/aiaccounts.py   新增 ~500L  档案 CRUD + IP 锁 + 同 IP 热切 + 漂移检测
vpntray/ai_exitmap.py   新增 ~380L  出口画像：遍历节点测 IP/国家/ASN，按 IP 聚类
vpntray/aiprobe.py      新增 ~350L  服务可接受性探针（五态 + 缓存 + 节流）
vpntray/aikeys.py       新增 ~280L  key 池（复用 DPAPI 封装）
vpntray/aiconsist.py    新增 ~250L  环境自洽检查（时区/语言/字体/中转域名），复用 disguise.py
vpntray/configgen.py    改   +90L   每档案一个 select 组（成员限定在 locked_ip 内）
vpntray/app.py          改   +180L  档案生命周期、漂移监控、同 IP 热切、粘性拦截
vpntray/webui.py        改   +8 路由  /api/ai_profiles, /api/ai_exitmap, /api/ai_probe, /api/ai_consist
assets/index.html       改   +2 页   「AI 账号」双视图 + 「出口画像」
vpntray/modules.py      改   +1 场景 ai-services
vpntray/settings.py     改   +6 键   ai_sticky / ai_probe_interval / ai_purity_floor / ai_view / ai_port_base / ai_drift_alert
tests/test_aiaccounts.py      新增  档案/IP锁/热切/漂移（目标 +25 例）
tests/test_ai_exitmap.py      新增  聚类正确性（mock trace 响应）
tests/test_aiprobe.py         新增  五态判定矩阵（mock 状态码）
```

### 7.2 `ai_exitmap.py`：出口画像（本产品的技术核心）

**问题**：怎么知道「哪些节点共用同一个出口 IP」？

**方案：离线画像 + 增量刷新**

```python
def build_exitmap(nodes: list[str], api, mixed_port: int, budget_s: int = 300) -> dict:
    """遍历节点，逐个测出口 IP 并聚类。

    代价：N 节点 × (切换 ~0.3s + trace 请求 ~0.5s)。100 节点约 80 秒。
    频率：订阅更新后 / 用户手动「重建画像」/ 每天一次。不是实时。
    """
    exits: dict[str, dict] = {}
    for n in nodes:
        api.select(n)                       # 走现有 api.py 的 /proxies/<name>
        info = trace_exit(mixed_port)       # GET https://www.cloudflare.com/cdn-cgi/trace
        if not info:
            continue                        # 死节点跳过，不写进画像
        ip = info["ip"]
        e = exits.setdefault(ip, {"ip": ip, "loc": info["loc"], "nodes": [],
                                  "probe": {}, "purity": None})
        e["nodes"].append(n)
    return {"version": 1, "built_at": int(time.time()), "exits": exits,
            "node_map": {n: ip for ip, e in exits.items() for n in e["nodes"]}}
```

**为什么用 `cdn-cgi/trace`**：一次请求同时返回 `ip=`、`loc=`、`loc`、`warp=`，纯文本，无鉴权，不涉及任何用户凭据。比调 One-IP 快且免费。**但它只测「链路可达 + 出口 IP」，不测「AI 服务接不接受」——那由 aiprobe 负责。**

**节点抖动时的自动热切**：

```python
def heal_same_ip(profile, exitmap, api) -> bool:
    """当前节点死了 → 在 ip_pool 里找一个活的，切过去。IP 不变，风险为零。"""
    for n in profile["ip_pool"]:
        if n == profile["bind_node"]:
            continue
        if api.delay(n) is not None:        # 有延迟 = 活的
            api.select(n)
            profile["bind_node"] = n
            log.info("同 IP 热切：%s → %s（出口 %s 不变）", old, n, profile["locked_ip"])
            return True
    return False   # 整组都死了 → 告警，由用户决定是否解锁换 IP
```

**这解决了粘性与可用性的矛盾**：不需要跨 IP 切换就能扛住单节点故障，机场只要有一台落地机挂多个节点（很常见），体验就是「永不掉线且 IP 不变」。

### 7.3 `aiprobe.py`：服务可接受性（五态）

**铁律：探针不带任何用户凭据**。碰 key 会直接把账号打进风控样本。

| 观测 | 判定 | 含义 | 动作 |
|---|---|---|---|
| 200/204/301 无挑战特征 | `ok` | 出口被接受 | 可绑定 |
| 403 + `cf-mitigated: challenge` | `challenge` | IP 信誉不足 | 换更干净的出口 |
| 403 + 地区提示 | `region_blocked` | 地区封禁 | 换地区 |
| 429 | `rate_limited` | 探针过频/共享 IP 被限 | 退避 |
| TCP 通但 TLS RST / SSL EOF | `tls_blocked` | 中间设备干预（HK 典型） | 换地区 |
| 超时 | `unreachable` | 节点死了 | 换节点 |

**探针端点**：

| 服务 | URL | 期望 |
|---|---|---|
| openai | `https://chatgpt.com/cdn-cgi/trace` | 200 + `loc` |
| anthropic | `https://claude.ai/cdn-cgi/trace` | 200 |
| gemini | `https://gemini.google.com/` | 200/302 |
| xai | `https://api.x.ai/` | 401（可达且未地区拦） |
| perplexity | `https://www.perplexity.ai/` | 200 或 403 需区分 |

**节流**：同服务同出口 10 分钟最多一次（`ai_probe_interval` 可改）；结果缓存 `data/ai_probe_cache.json`；真实请求结果回填，减少主动探测。

**注意 `disguise.py:381` 的既有结论**：用第三方中转（`ANTHROPIC_BASE_URL`）时，中转域名会进 system prompt —— 探针要区分「直连官方端点」和「走中转」两种情形，后者即使 IP 干净也可能被判高危。

### 7.4 `configgen.py` 改造

```python
def _ai_profile_groups(node_names, settings, profiles, exitmap) -> list[dict]:
    groups = []
    for p in profiles:
        if not p.get("enabled"):
            continue
        pool = [n for n in node_names
                if exitmap["node_map"].get(n) == p["locked_ip"]      # ★ IP 锚定
                and purity_ok(n, p["purity_floor"])
                and not is_blocked_region_for_service(n, p["service"], settings)]
        if not pool:
            log.warning("档案 %s 没有可用出口节点（locked_ip=%s），本轮不建组",
                        p["id"], p["locked_ip"])
            continue
        pool.sort(key=lambda n: (0 if n == p["bind_node"] else 1, delay(n)))
        groups.append({"name": p["bind_group"], "type": "select", "proxies": pool})
    return groups
```

**必须遵守的既有约束**（`modules.py:263` 注释已写明）：mihomo 遇到引用不存在策略组的规则会**直接起不来**。建组与插规则必须用同一判断。档案组为空时宁可不建组并告警，也不能建空组。

### 7.5 `app.py` 接入点

1. **启动/档案变更**：重建配置 → `configgen.build → write → api.reload` → `_apply_saved_selection()` 后把各档案 `bind_node` 钉回去
2. **`_loop_health`（app.py:2168，20s）**：每轮比对实际出口 IP 与 `locked_ip`；不一致 → 记 `drift_log` + 告警；当前节点死 → 调 `heal_same_ip`
3. **`select_node()`（app.py:1193 后）**：目标组属于某档案时，校验 `exitmap[target] == locked_ip`，不等则拒绝并返回「该节点出口为 X，与锁定 IP Y 不同」

---

## 8. 决策记录（2026-11-28 拍板）

| # | 问题 | 决定 |
|---|---|---|
| 1 | 定位 | **开源产品**，MIT，含作者赞赏码，**零遥测** |
| 2 | 场景 | 网页聊天与开发者 API **并重**，桌面端优先 |
| 3 | 登录态 | **不碰**。只做「风控可能性」的静态提示，不做账号状态检测 |
| 4 | 平台 | **仅 Windows** |
| 5 | 粘性时长 | **永久锁定**（不是 15 分钟/1 小时） |
| 6 | 切换粒度 | **允许切同 IP 的其它节点**——服务端看到的 IP 不变即安全 |
| 7 | 主备出口 | 默认**绝对单 IP**（主备切换本身就是漂移） |
| 8 | 漂移处置 | **告警 + 记录 + 标红**，不强制回切（回切=第二次漂移） |
| 9 | 隔离层级 | 端口级 + 文档指导独立浏览器 profile |
| 10 | purity 门限 | 全局 60，允许档案覆盖 |
| 11 | 探针周期 | 10 分钟，用户可改 |
| 12 | 被动学习 | **要**（P1，读 /connections） |
| 13 | trace 端点 | 认可；第 0 周先实测三个服务的 trace 可达性 |
| 14 | 呈现粒度 | **简单版 + 专业版**；软件本身**双视图** |
| 15 | 档案绑定 | 节点名 + 指纹兜底 |
| 16 | 换订阅 | **按指纹找回**，找不到标「出口丢失」，不静默改绑 |
| 17 | 旧 AI 组 | 保留为**隐式默认档案**，不建档案的用户行为不变 |
| 18 | DPAPI key | 可接受；导出默认不含 key |
| 19 | P0 范围 | **全做**（10 项） |
| 20 | 第 0 周实验 | **做** |

---

## 9. 里程碑

### 第 0 周（3 天）：先证伪

**假设 A**：出口 IP 稳定性与 AI 服务可接受性显著相关。
**假设 B**：现有自动测速（`url-test`）在破坏稳定性。
**假设 C**：同机场多节点共用出口 IP 是常见现象（决定「同 IP 热切」有没有用武之地）。

**实验**（脚本 `tools/exit_probe.py`，已随本文件交付）：
1. 全节点遍历，采出口 IP + loc，统计**同 IP 聚类规模**（验证假设 C）
2. 三个性质不同节点（日/新/美）× openai/anthropic，每 5 分钟采一次，24 小时（验证 A）
3. 对照组：开 `url-test` 自动切换，统计出口 IP 日漂移次数（验证 B）

**决策门槛**：
- 假设 C 成立且同 IP 组平均 ≥2 → 「同 IP 热切」是核心功能，优先级最高
- 假设 C 不成立（一节点一 IP）→ 热切降级为「解锁换 IP 的引导流程」，回到单节点锚定
- 假设 B 成立（日漂移 > 10 次）→ 明确提示用户关闭 AI 场景的自动测速
- 假设 A 不成立 → 收缩到「只做服务探针 + 地区矩阵」，砍掉档案层（省一个月）

### 第 1–3 周：P0（10 项全做）

出口画像 → 档案 → 一档一组 → 永久锁 → 同 IP 热切 → 漂移告警 → 五态探针 → 环境自洽 → 双视图 → API。
标准：`pytest tests -q` 从 **358** 涨到 **≥410**，新增三组用例。

### 第 4–8 周：P1

端口隔离 → key 池 → 一键诊断 → 被动学习 → 流量计量。

### 之后：P2 + 开源打磨

---

## 10. 开源产品化

| 项 | 做法 |
|---|---|
| License | MIT（`LICENSE`），代码可自由使用/修改/分发 |
| 赞赏码 | `README.md` 底部「如果它帮到你」+ 设置页「关于」；**不弹窗、不阻塞、不内嵌付费** |
| 零遥测 | 明确写入 README：不上报任何使用数据；探针只请求公开的 `cdn-cgi/trace` 与 AI 服务首页，**不携带任何凭据** |
| 贡献 | `CONTRIBUTING.md`（提交前跑 `pytest tests -q`）+ issue 模板（bug/feature）+ PR 模板 |
| 版本 | 沿用现有单一真相：`vpntray/webui.py:26 UI_VER`；`CHANGELOG.md` 按现有 README 更新日志格式 |
| 隐私说明 | `PRIVACY.md`：本地存储清单（settings/ai_accounts/ai_exitmap/ai_probe_cache），DPAPI 加密字段，换机器失效 |
| 首启引导 | 三步：导入订阅 → 建第一个档案（自动选出口）→ 跳转简单视图 |

---

## 11. 风险与未知

| 风险 | 影响 | 缓解 |
|---|---|---|
| **探针被风控** | 打标 IP，适得其反 | 10 分钟节流、只用无鉴权端点、优先复用真实流量结果 |
| **出口画像耗时** | 100 节点约 80 秒，期间会切节点 | 明确显示进度条 + 「期间网络会短暂抖动」提示；只在用户主动时/订阅更新后跑 |
| **单机场无同 IP 兄弟** | 热切退化为「解锁换 IP」 | 状态页明示「该出口仅 1 个节点，无冗余」；引导配置多订阅 |
| **节点命名不规范** | region_rank 失效 | 用 `trace` 的 `loc` 反推真实地区，不猜名字（画像阶段顺带采集） |
| **mihomo 建空组导致内核起不来** | 全盘不可用 | 沿用 `modules.py` 的 `errs` 校验模式；空组不建 + 告警 |
| **时区自动对齐影响其它程序** | 用户体感异常 | 复用 `disguise.py:284` 的「记录原值可还原」，且默认 `tz_follow=false`，首次使用时显式询问 |
| **未验证**：AI 服务对不同机场 IP 段的容忍度差异 | 影响出口择优 | 第 0 周顺带采集，不单独设里程碑 |

---

## 12. 与 1.3.1 的关系

- 内核、订阅、分流、系统代理、托盘、Web 控制台**全部不动**
- `_ai_group()` 从「一个全局 AI 组」演进为「每档案一组」；不建档案时退化为原有全局组，**老用户行为完全不变**
- `disguise.py` / `aienv.py` 的既有能力（UTC+8 判定、时区对齐、启动器生成、中转域名检查）**直接接入档案**，不重写
- 一句话：**把「香港节点过不去」这一行注释，扩展成一套能持续回答「我这个账号现在这个 IP、这个时区、这个中转，Claude 还认吗」的系统，并且保证它明天还是同一个 IP。**

---

## 13. 实现对照（1.4.0，2026-11-28 已落地）

P0 十项全部写进代码，`python -m pytest tests -q` → **528 passed**（接手时 358）。

| 文档要求 | 落地位置 | 状态 |
| --- | --- | --- |
| 出口画像（节点 → 出口 IP 聚类） | `vpntray/ai_exitmap.py`（`build` / `pool` / `ip_of` / `rank_pool` / `freshness`） | ✅ |
| 档案 CRUD | `vpntray/aiaccounts.py`（`load` / `upsert` / `remove` / `validate`） | ✅ |
| 一档一组（`AI-<id>`） | `vpntray/configgen.py` `_ai_profile_groups` | ✅ |
| 一档一端口 | `configgen._ai_profile_listeners`（`ai_port_base` 起，mixed） | ✅ |
| 永久锁 IP（换节点不换 IP） | `aiaccounts.lock` / `unlock` / `assign_node` | ✅ |
| 同 IP 热切 | `aiaccounts.heal_same_ip` + `aisticky.tick` | ✅ |
| 漂移告警 | `aiaccounts.note_exit` / `drift_count` + `app._tick_sticky` | ✅ |
| 五态服务探针 | `vpntray/aiprobe.py`（六态：ok/challenge/region_blocked/rate_limited/tls_blocked/unreachable） | ✅ |
| 环境自洽 | `vpntray/aiconsist.py`（时区/语言/字体/中转域名，block-warn-info） | ✅ |
| 双视图 | `assets/index.html` 的 `renderAiAcc`（simple 卡片 / pro 表格） | ✅ |
| API（AI 客户端可操作） | `webui._routes_aiaccount`（11 条 HTTP 路由）+ `aiops` 10 个 AI 工具 | ✅ |

### 补完的三个缺口（同版追加）

初版交付时诚实标了三个没做到的，这一轮补掉：

| 缺口 | 落地 | 为什么这么做 |
| --- | --- | --- |
| 订阅只认 YAML，失败不回退 | `vpntray/sublinks.py`：9 种分享链接（ss/ssr/vmess/vless/trojan/hysteria2/tuic/socks5/http）；`subscription.fetch_and_parse` 做 UA 协商（clash.meta → v2rayN/6.31 → ClashforWindows/0.20.39，只在「格式不对」时换，网络错不换）；`app._sub_fallback` 当前订阅拉不动时自动切列表里下一条（最多 2 条，带 `_sub_fallback_busy` 防回切死循环） | 订阅是用户自己导的，软件不能挑机场；而 2026-11 那次「55 节点全挂」的真因就是机场软拒绝，旧版只写 `sub_error` |
| 出口信誉只排序不拒绝 | `configgen._ai_purity_filter`：`ai_purity_floor` 硬门槛，应用在 AI 档案组 | 三条取舍：没测过的节点保留（未知≠差）、全剔光则整体回退（组消失＝功能失效）、只影响 AI 组（普通浏览不该被限制） |
| IPv6 出口泄漏 | `ai_exitmap.is_v6` / `v6_nodes`：v6 出口节点不进 AI 池，画像标出数量，锁 v6 时建组 warn，巡检按 IP 去重告警 | 实测 3/55 节点出口是 v6；地址族一变，风控当「另一台设备」，与换国家同级 |

### 与文档设计的偏差（有意的三处）

1. **探针是六态不是五态**：原设计 ok/challenge/region_blocked/tls_blocked/unreachable，
   实现里拆出 `rate_limited`（HTTP 429）—— 它跟「地区封锁」的处置完全不同：
   前者是等一会儿，后者是换出口。
2. **未知节点默认放行**：`assign_node` 遇到「画像里查不到这个节点」时放行并提示
   重建画像，而不是拒绝。未知 ≠ 不匹配；把未知当不匹配会让新订阅节点全部不可用。
3. **同服务多档案时不插域名规则**：文档写「按档案插规则」，实现里发现两个启用档案
   同属一个服务时插哪条都会把 A 的流量送去 B 的出口，改成只 warning 不插。

### 真机实测：出口画像在 55 个真实节点上的形状（2026-11-28）

跑法：`tools/exitmap_kernel.py` 起一个独立 mihomo（17891 / 19091，不碰主通道 7891），
`tools/exitmap_scan.py` 遍历主组全部节点、逐个切、测 `cdn-cgi/trace`、按 IP 聚类。

**结果：55 个节点 → 38 个不同出口，0 失败，116 秒。**

| 池大小（同 IP 的节点数） | 组数 | 覆盖节点 |
|---|---|---|
| 1（独苗，换节点=换 IP） | 27 | 27 |
| 2 | 9 | 18 |
| 3 | 1 | 3 |
| 7 | 1 | 7 |

- 最大池：`67.159.48.146`（SG / SIN）被 **7 个节点**共用 —— `🇸🇬新加坡01-0.1倍` 到 `05` 与 `🇸🇬AWS新加坡01/02`。
- 出口地区分布：US 21 / JP 9 / SG 6 / TW 2。
- **3 个出口是 IPv6**：`2605:8340:0:4d::2`、`2605:8340:0:57::2`、`2602:feda:f396:754c:88f3:4dd5:93b6:e9f6`，都在美国。

三条从数据里长出来的产品规矩（已落地）：

1. **「换节点不换 IP」只覆盖一半节点**。27/55 是独苗，换节点就是换 IP。
   所以卡片上的「可换」不能只显示个数：池 = 1 时写「没有同出口的备选，换节点就等于换 IP」，
   池 ≥ 2 才写「N 个节点同出口，换节点不换 IP」。数字好看但语义错误比不显示更糟 ——
   用户会以为随便换都安全。
2. **地址族也是一次身份变化**。锁在 IPv6 出口上、之后被迫切到 IPv4 节点，
   在服务端看来与「换了个国家」同级。卡片在 v6 出口后加 `· IPv6` 标注，
   解锁/重锁时要把这一点说清，而不是偷偷切到 v4。
3. **画像必须独占内核 —— 实测坐实了**。同一份节点表跑在主实例上时 55/55 全假失败
   （App 的健康验证任务同时在切同一个 selector），换到独立内核后 0 失败。
   这也是 `AiSticky.rebuild` 先 `acquire()` 拿内核独占锁、跑完切回原节点的原因。

### 仍未验证

- 面板双视图在真实 `/api/state` 下的刷新手感（已用 `tools/ui_mock.py` 喂真实 state 验过渲染与布局，未在真实实例里连点几分钟）
- 从旧版本升级：`data/settings.json` 缺 6 个新键时走默认值，`ai_accounts.json` 不存在时视为无档案

## 14. 下一步（P1 起点）

P0 已完成，P1 按文档 §5 推进：多账号同服务分流、探针结果参与自动选池、
订阅换代时自动重算池、漂移趋势图。

