# VPN Tray

**[⬇ 下载最新版](https://github.com/ayuanjc/VPNTray/releases/latest)** · Windows 10/11 · 解压即用，不用装 Python

常驻托盘的**分流代理**：内嵌 [mihomo](https://github.com/MetaCubeX/mihomo) 内核，国外走机场、国内直连，
出口切换在本地网页控制台里点一下就完事。不需要管理员权限，不装驱动，不写系统目录。

```
解压 → 双击 VPNTray.exe → 托盘出现橙色盾牌
双击图标 / 右键「打开控制台」 → http://127.0.0.1:7892/
第一次用：同意协议 → 把订阅链接粘进「订阅」→ 添加
```

![控制台](assets/screenshot.png)

> **声明**：本软件是个人学习网络协议与分流技术的本地工具，**不提供任何代理服务、节点、线路或订阅**，
> 也不运营任何服务器。界面里出现的节点、流量、套餐信息全部来自使用者自行配置的第三方订阅，与作者无关。
> 请在遵守所在地法律法规及所用服务商条款的前提下使用，后果自负。

> 装了火绒 / 360 / 电脑管家？它们可能拦住本程序写系统代理（日志里 `重新接管系统代理失败: [WinError 5]`）。
> 放行一次即可，见 [9.1](#91-火绒--360--电脑管家-拦住系统代理)。

---

## 1. 它做了什么

| 环节 | 行为 |
|---|---|
| 订阅 | 多条订阅并存、一键切换（按剩余流量排序）；启动自动拉取，默认每 6 小时更新并热重载 |
| 套餐 | 从订阅里解析「剩余流量 / 到期时间」，左上角常驻显示，快用完变色 |
| 分流 | 内网直连 → 场景模块规则 → 订阅规则 → `GEOSITE,cn` / `GEOIP,CN` 直连 → 其余走代理 |
| 内核 | 托管 `bin/mihomo.exe`（v1.19.32），崩溃自动重启（退避，最多 6 次），孤儿内核自动清理 |
| 系统代理 | 接管 Windows 系统代理到 `127.0.0.1:7891`，退出时精确还原你原来的设置 |
| 选节点 | 先测延迟，再用两次真实 HTTPS 请求验证，只选真的能上网的那个 |
| 健康看护 | 每 45 秒探当前节点，连续失败自动换；每 20 秒检查系统代理有没有被别人改走 |
| 场景模块 | 「一组域名 + 一个出口」写成 `data/modules/*.json`，面板里可增删改，改完热重载；生成时按「一个域只归一个组」仲裁，9 个游戏模块已合并成「游戏加速」 |
| 断网急救 | 12 项逐项体检 + 13 个就地修复动作 + 可复制的纯文本报告 |
| 校园网自动登录 | 自动认门户（Dr.COM / 深澜 / ePortal / 通用表单 / 自定义），掉线自动重登，登完把系统代理接回来 |
| AI 页 | 独立一级界面：AI 编程工具（Claude Code / Codex / Gemini CLI / CCR 到底有没有走代理） + AI 通道（出口 / 节点 / 时区）+ AI 接口（token / 权限） |
| AI 接口 | `/ai/v1` 双端点，40 个工具，三级权限，让 AI 直接读状态、改配置、跑动作 |
| OCR 桥 | 托盘内守护 `127.0.0.1:8791`：端口没人听就拉起，掉线自动补；阿里云 AI 端点规则直连 |
| 诊断内核 | 内嵌 Yuan's Network Doctor：看完读事件、归因到原因（带事件证据链）、一键修复与撤销；系统 DNS 被投毒这类事直接点名，不再靠 ping 猜 |

端口：混合代理 `7891`、内核 API `9091`、控制台 `7892`、本机 DNS `127.0.0.1:53`（可选），
全部只监听 `127.0.0.1`。特意避开常见客户端用的 `7890 / 7897`，可以和别的代理软件共存。

---

## 2. 五分钟上手

1. 解压到一个**不含中文和空格**的目录（例如 `D:\VPNTray`），双击 `VPNTray.exe`
2. 第一次启动会弹使用协议，点「我已阅读并同意」
3. 打开控制台 → 左栏「订阅」→ 粘贴订阅链接 → 「添加」
4. 回到「概览」，等右上角亮绿灯、显示延迟数字，就通了
5. 打不开网页？左栏「扩展」→「断网急救」→ 一键体检，哪一条红，那一行右边就有对应的修复按钮

---

## 3. 控制台

深色、窄边、一屏一件事。左侧栏分六页：概览 / 节点 / 场景 / 扩展 / 订阅 / 设置。
数据每 1.5 秒刷新一次，切换节点、测速这类耗时动作走后台队列，界面不卡。

### 3.1 概览

当前节点（旗标 + 名称 + 延迟 + 纯净度）、上下行实时速率、累计流量、活动连接数、
当前模式（规则 / 全局 / 直连）、以及四个开关：系统代理、开机自启、自动优选、节点自愈。
下面的流量曲线和日志（最近 200 行，可折叠）跟着刷新。

### 3.2 节点

每行 `序号 · 旗标 · 节点名 · 纯净度 · 延迟`，当前节点高亮，点任意一行即切换。

- **筛选**：顶部一排地区 chip（全部 / 香港 / 日本 / 美国 / 台湾 / 新加坡…，带节点数），
  点一下只看这个地区，再点「全部」取消
- **搜索**：按节点名、地区、`IEPL`、`家宽` 过滤；一旦输入自动回到「全部」，
  避免「选了日本又搜香港 = 一行都没有」
- **排序**：按延迟 / 按纯净度 / 按名称；筛选与排序记在 `localStorage`，下次打开还是原样
- **测速**：行内延迟数字可单点重测（<1 秒）

### 3.2.1 纯净度怎么算

先拿出口 IP 画像，再折算成 0–100 分。画像优先走 One-IP（`ip.net.coffee`），
它给综合信任分与判定标记；挂了回退 `ipapi.is`，再不行回退 `ip-api.com`，
当前用的哪一家显示在分数后面，例如 `纯净度 62（One-IP）· 一般`。

| 分数 | 等级 | 含义 |
|---|---|---|
| 85–100 | 极洁净 | 住宅 / ISP 原生 IP，ChatGPT、流媒体、银行风控都过 |
| 70–84 | 良好 | 能用，个别严格的站会拦 |
| 50–69 | 一般 | 机房 IP，流媒体多半不行，ChatGPT 常被拦 |
| < 50 | 较差 | 被标记的脏 IP，建议别用 |

回退算法的起评分 100：Tor 出口 −45、滥用标记 −40、机房 IP −30、代理标记 −28、
VPN 标记 −22、落地国家与节点标称不符 −18、爬虫库 −15、保留地址 −30。
结果缓存在 `data/purity.json`，24 小时内不重复测。

> 节点名对上就复用缓存，所以换订阅后同名节点秒出分数；名字不同则自动忽略，没有副作用。

### 3.3 场景 / 模块

一个**模块**就是「一组域名 + 一个出口」。内置两个（Steam、GitHub），
面板上「+ 新建」可以随便加，改完立即热重载，不用重启程序。

模块文件：`data/modules/<key>.json`，一个文件一个模块，`key` 就是文件名。

| 字段 | 说明 |
|---|---|
| `key` | 唯一标识，`^[a-z0-9][a-z0-9_-]{1,31}$`，重命名等于新建 |
| `title` | 显示名，也是策略组名，**模块之间不能重名** |
| `kind` | `scene`（建策略组）或 `rule`（只插规则，不建组） |
| `enabled` | 关掉 = 不建组也不插规则，规则直接落到后面的 CN 直连 / 代理 |
| `group` | `{type, auto, auto_title, probe, interval, timeout, target}`，`type` ∈ `select / fallback / url-test / load-balance` |
| `match` | `{domains[], rules[], cidrs[]}`；`domains` 走 `DOMAIN-SUFFIX`，`rules` 是原样规则，`cidrs` 带 `no-resolve` |
| `prefer_regions` | 建组时优先挑这些地区的节点 |
| `pinned` | 钉死的出口节点名；留空 = 交给策略组自己选 |
| `builtin` / `icon` / `order` | 内置标记、图标、排序 |

上限：64 个模块 / 每个 400 条域名 / 200 条规则。规则类型只允许白名单里的 18 种，
目标组由程序拼，不允许你在规则里写 `DIRECT` 之类的旁路——防止一条手写规则把整个分流打穿。

- `group.auto` 且 `kind=scene` 且可用节点 ≥2 时，额外建一个「XX 自动」子组（`url-test`，`tolerance=50`）
- 组名与订阅里的组重名时，本轮跳过该模块并在 `app.log` 记一条 WARNING（重名会让内核起不来）
- 内置模块只在首次运行物化一次（`data/modules/.seeded`）；删掉不会自己复活，
  想恢复就在面板点「恢复内置」，自建模块不受影响
- 模块增删改后：重写 `config.yaml` → 调内核热重载 → 恢复上次选择的出口

规则插入顺序（自上而下逐条匹配，命中即走）：

```
局域网直连 → AI 域名 → 各模块规则（按 order）→ CN 补充规则
→ 订阅规则 → GEOSITE,cn,DIRECT → GEOIP,CN,DIRECT → MATCH,主组
```

### 3.4 订阅

多条订阅并存，`single` 模式只用当前这条，`merge` 模式把所有订阅的节点合成一个池
（同一机场多个账号时用）。列表里显示剩余流量、到期时间、节点数、上次更新时间；
每 6 小时自动更新，也可以点「立即更新」。

### 3.5 扩展

零碎小件都收在这一页：

| 卡片 | 作用 |
|---|---|
| **断网急救** | 12 项体检 + 就地修复 + 报告复制，见 [第 4 章](#4-断网急救) |
| **GitHub 链路** | 五项链路自检（DNS / TCP / TLS / 响应 / 实际拉取），失败可自动把出口切到能连上的节点 |
| **本机解析** | 拉起 `127.0.0.1:53` 的本地 DNS 兜底，专门伺候 Node / c-ares 这类绕过系统代理的程序 |
| **校园网** | 认门户、存学号密码、掉线自动重登（1.0.0 新增），见 [3.5.1](#351-校园网) |

AI 那两块（AI 通道 / AI 接口）从 1.0.1 起搬到独立的一级页面，见 [3.5.2](#352-ai-页ai-通道--ai-接口--ocr-桥)。

#### 3.5.1 校园网

宿舍 / 教学楼的 Wi-Fi 通常要过一道门户认证，掉线后网页会被劫持到登录页。这一卡把它自动化：

1. 点「探测」——程序拿 `generate_204` 探针试一次，被劫持就看 `Location`，顺手把认证页地址回填到设置里，并把识别出的类型标在徽标上（Dr.COM / 深澜 / ePortal / 通用 / 自定义）。
2. 填学号和密码，打开右边的「自动重登」。
3. 之后每 30 秒（可在接口里调 15~600）看一眼：通了什么都不做；被劫持才登录；真断网不折腾。失败按 30/60/120/300 秒退避。
4. 登录成功后自动清 DNS 缓存、把系统代理接回来、网关变了就重启内核 —— 不用手动点「重启内核」。

认不出的门户（各校自研系统）用「自定义」：填认证页地址，模板里写 `{user}` `{pass}` `{ip}` `{mac}` `{portal}`，程序把你的值替换进去直接发请求。要验证码的门户只提示、不硬刷，避免把账号刷锁定。

配置存在 `settings.json`：`campus_enabled`、`campus_provider`、`campus_user`、`campus_pass`（DPAPI 封装）、`campus_portal`、`campus_template`、`campus_interval`、`campus_auto_open`。

#### 3.5.2 AI 页：AI 通道 / AI 接口 / OCR 桥

左栏「AI」是 1.0.1 新开的一级页面。以前这三块塞在「扩展」页最下面，出事的时候正好是最想看一眼的那三块，却要先滚到底。

| 卡片 | 看什么 |
|---|---|
| **AI 通道** | AI 专用出口组现在挂哪个节点、出口 IP 落在哪个国家、时区是否对齐、要不要拉启动器 |
| **AI 接口** | token（默认打码，点「复制」才显形）、权限级别（read / write / full）、40 个工具、接口地址 |
| **OCR 桥** | `127.0.0.1:8791` 在不在听、模型名、已转张数、认字成功/失败、缓存命中；「重启桥」= 按端口结束 node 再拉起；右边开关控制托盘内的守护 |

![AI 页](assets/screenshot-ai.png)

OCR 桥为什么归 VPNTray 管：把图片交给模型之前，DSH 会先送到本机 8791 换成文字。那个端口后面是一个 node 进程（`ocr-router/server.mjs`），它没在听的时候，模型调用直接 `ECONNREFUSED`，界面上看起来就是「模型不可用」或者一直转圈 —— 用户的第一反应永远是去重连节点。托盘程序本来就常驻，所以顺手把它看住：

- 探活走 `GET /health`（1 秒超时），**不用 TCP connect** —— 端口被别的程序占着时 connect 一样成功，那是最容易误判成「活着」的假象。
- 只拉起目录里**确实有 `server.mjs`** 的地方（`settings.ocr_bridge_dir` 可指定，默认 `E:\Desktop\AI\wechat\ocr-router`），不猜命令。
- 「重启桥」只杀**确实监听这个端口的 `node.exe`**；占用者是别的程序（比如你自己起的服务）时拒绝动手，并把进程名报出来。
- 退出 VPNTray **不杀 node**：OCR 桥和托盘生命周期解耦，重启托盘不该打断正在跑的识别任务。所以「关掉开关」也只是停自检，不杀进程。
- 这条链路与代理无关：`ocr-router` 模块把 `dashscope.aliyuncs.com` 等阿里云域名写死 `DIRECT`，**内核全挂的时候它照样能用**。

相关设置：`ocr_bridge`（默认 true）、`ocr_bridge_dir`、`ocr_bridge_port`（8791）、`ocr_bridge_interval`（30 秒）。HTTP 端点：`/api/ocr/status`、`/api/ocr/restart`、`/api/ocr/config`；状态在 `/api/state` 的 `state.ocr`。

### 3.6 设置

运行模式（规则 / 全局 / 直连）、开机自启、系统代理开关、日志级别、检查更新、
以及维护动作：纯净度（当前 / 全部）、带宽测速、重启内核、断开全部连接、扫描代理冲突、退出程序。
所有确认框都是页面内自绘弹窗（Enter 确定 / Esc 取消），不弹 Windows 原生对话框。

---

## 4. 断网急救

「网突然不能用了」在这一页变成可点的一屏。一轮体检 5～7 秒，跑在独立线程里，面板轮询不受影响。

![断网急救](assets/screenshot-tools.png)

### 4.1 12 项体检

| 项 | 看什么 |
|---|---|
| 网卡 / 链路 | 拿到哪个 IP、属于家用 / 校园 / NAT、有没有默认网关 |
| 网关连通 | ping 网关的丢包与延迟（判断是本地链路还是上游） |
| 系统 DNS 配置 | 指向谁、是静态还是 DHCP、有没有兜底 |
| 本机解析 53 | `127.0.0.1:53` 有没有人在解析，是否该开 |
| 域名解析 | 用系统 DNS 和公共 DNS 各问一次同一个域名，区分「本机 DNS 坏了」和「真的断网」 |
| 系统代理 | 指向 `127.0.0.1:7891` 但没人监听？还是被别的软件改了？ |
| 代理内核 | `7891 / 9091` 两个端口在不在听 |
| 直连出口 | 绕过代理打 204 探针：通、不通、还是被门户劫持 |
| 链路 MTU | `ping -f` 倒推 MTU，1428 是 PPPoE 的典型值；分片全丢也能看出来 |
| hosts 文件 | 几条屏蔽、几条重复、文件是不是被设成只读 |
| 代理软件冲突 | 别的 Clash / v2rayN / sing-box 在抢系统代理或 TUN |
| IPv6 | 有没有全局地址（没有不影响 IPv4 上网） |

每条都给**证据**而不是结论：具体 IP、具体毫秒、具体端口、具体文件名。

### 4.2 13 个修复动作

| 动作 | 做什么 | 管理员 |
|---|---|---|
| `flush_dns` | `ipconfig /flushdns` | 否 |
| `fix_proxy` | 清空系统代理并关掉「系统代理」意图 | 否 |
| `start_dns` | 拉起本机解析 `127.0.0.1:53` | 否 |
| `restart_kernel` | 重启 mihomo（连接会断一下） | 否 |
| `fix_dns` | 网卡 DNS 固定成公共 DNS | 是 |
| `fix_dns_keep_local` | 给现有 DNS 补一个公共兜底 | 是 |
| `dns_auto` | 网卡 DNS 改回自动获取 | 是 |
| `renew_ip` | `ipconfig /release` + `/renew` | 否 |
| `restart_adapter` | 禁用再启用默认网卡（断网约 3 秒） | 是 |
| `winsock_reset` | `netsh winsock reset` + `int ip reset`（要重启） | 是 |
| `fix_hosts` | 备份 → 删屏蔽条目 → 补回标准 localhost → 按域名去重 → `flushdns` | 是 |
| `open_portal` | 打开校园网 / 酒店认证页 | 否 |

`fix_hosts` 的具体规则：

- 只删「把域名指到 `0.0.0.0` / `127.0.0.1` / `::1` / `::`」的行，
  `127.0.0.1 localhost` 这种标准行留着
- 你自己写的正常映射（`10.0.0.9 nas.lan`）**一律不动**
- 同一域名出现多次只留第一条；注释和空行原样保留
- 先备份成 `hosts.vpntray-<时间戳>.bak`，同时留一份固定的 `hosts.vpntray.bak`
- 文件被破解补丁设成只读也能处理，写完自动 `flushdns`

**一键急救**只跑安全的四项：清缓存 → 清系统代理 → 拉起本机解析 → 重启内核。
要管理员权限的动作（改 DNS、重启网卡、Winsock、hosts）只列出来不硬干——
这个程序不会替你决定断网三秒。

单项修完会**就地复检**那一项，红的当场变绿，不用重跑整轮。

### 4.3 报告

点「复制」得到一份纯文本，坏的在最上面：

```
[BAD ] 系统代理：还挂着 127.0.0.1:7891，但没人监听
       ProxyEnable=1 ProxyServer=127.0.0.1:7891
       建议：清空系统代理（恢复直连）
[OK  ] 网关连通：网关 172.50.86.1 3ms 无丢包
[WARN] hosts 文件：3 条屏蔽（internetdownloadmanager.com, live.altium.com…）
       建议：备份并修复 hosts
```

### 4.4 命令与 AI 接口

| 端点 | 方法 | 作用 |
|---|---|---|
| `/api/net/diagnose` | POST | 跑一轮体检（`{"refresh":true}` 强制重跑） |
| `/api/net/repair` | POST | 一键急救（默认安全四项） |
| `/api/net/fix` | POST | 单项修复 `{"action":"fix_hosts"}` |
| `/api/net/report` | POST | 拿纯文本报告 |

AI 侧对应四个工具：`net.diagnose` / `net.report`（read）、`net.fix` / `net.repair`（full）。

---

## 5. AI 接口

程序对外只开两个端点，别的什么都不暴露：

```
GET  /ai/v1/manifest   → 版本、权限级别、工具清单与参数说明
POST /ai/v1/call       → {"tool":"modules.list","args":{}} → {"ok":true,...}
```

鉴权：token 在 `data/settings.json` 的 `ai_api_token`（首次启动生成 32 位），
三种传法任选 —— `X-AI-Token: <token>`、`Authorization: Bearer <token>`、`?token=<token>`。
面板「扩展 → AI 接口」里能看、能复制、能重置。

```bash
curl -s http://127.0.0.1:7892/ai/v1/manifest -H "X-AI-Token: $TOKEN" | jq .level
curl -s -X POST http://127.0.0.1:7892/ai/v1/call -H "X-AI-Token: $TOKEN" \
     -H 'Content-Type: application/json' \
     -d '{"tool":"net.repair","args":{}}'
```

三级权限（`settings.ai_api_level`）：

| 级别 | 能力 | 典型工具 |
|---|---|---|
| `read` | 只看不动 | `status` `modules.list` `nodes.list` `subs.list` `log.tail` `net.diagnose` |
| `write` | 改配置、切节点 | `modules.save` `modules.delete` `scene.select` `node.select` `mode.set` `sub.*` |
| `full` | 会断网 / 会退出的动作 | `kernel.restart` `proxy.system` `winsock` 类、`test.speed` `update.apply` `app.quit` |

50 个工具，分四组：状态与清单（read）、模块与出口（write）、内核与系统（full）、网络体检与校园网（read/write/full 混合）。
1.4.0 起多了一组「AI 档案」：`ai.profiles` / `ai.exitmap` / `ai.consist`（read）、
`ai.profile.save` / `ai.profile.delete` / `ai.profile.lock` / `ai.profile.unlock` / `ai.sticky`（write）、
`ai.exitmap.build` / `ai.consist.apply`（full，前者要跑几分钟所以标了 `long`）。
AI 客户端能自己看到「这个账号锁在哪个出口、还能换哪几个节点、环境有没有破绽」，
也能自己锁、自己解锁 —— 但 `locked_ip` 不接受 `ai.profile.save` 直接改，
必须走 lock/unlock 两步，保证每次改 IP 都留一条可追溯的记录。
超权限调用返回 `{"ok":false,"error":"「重启内核」需要 full 权限，当前上限是 write","need":"full"}`，
不会半执行。`test.speed` / `test.purity` 是后台排队，立刻返回 `{"ok":true,"queued":true}`。

> 想彻底关掉：面板里关「AI 接口」，或者把 `ai_api_enabled` 设成 `false`，之后 `/ai/v1` 一律 401。

---

## 6. 托盘菜单

左键双击打开控制台；右键菜单从上到下：

- 状态（当前节点 · 延迟）、实时速率、当前订阅的账户信息
- **切换节点**（子菜单，按地区分组，当前节点打勾）
- 模式：规则分流 / 全局代理 / 全部直连
- 测延迟、自动优选、节点自愈、系统代理、开机自启、本机解析
- 打开控制面板、断开全部连接、重启内核、打开日志目录、退出

---

## 7. 目录结构

```
VPNTray/
├── VPNTray.exe            主程序（onedir）
├── _internal/             Python 运行时 + 打包进去的 assets（别删）
├── bin/
│   ├── mihomo.exe         内核
│   └── GeoIP.dat / GeoSite.dat / country.mmdb
├── data/                  运行时数据（删了会自动重建）
│   ├── config.yaml        由订阅 + 模块生成的配置
│   ├── settings.json      你的设置（含 AI token）
│   ├── modules/           场景 / 规则模块，一个文件一个模块
│   ├── subscriptions.json 订阅列表
│   ├── sub_cache.yaml     订阅原始备份
│   ├── purity.json        纯净度缓存
│   ├── sysproxy_backup.json  接管前的系统代理设置
│   ├── feedback/          生成的反馈包
│   ├── ui/                内核自带的 metacubexd 面板
│   └── logs/              app.log / kernel.log
└── 首次使用.txt / README.md
```

源码树里另有 `vpntray/`（Python 包）、`assets/`（控制台单文件前端 + 图标）、
`tools/`（自检与辅助脚本）、`tests/`（单元测试）。

---

## 8. 关键设置（`data/settings.json`）

| 键 | 默认 | 说明 |
|---|---|---|
| `sub_url` / `sub_active` | — / `0` | 老字段，迁移到 `subscriptions.json` 后只读 |
| `sub_mode` | `single` | `single` 只用当前订阅；`merge` 合并所有订阅的节点 |
| `sub_update_hours` | `6` | 订阅自动更新间隔，`0` = 关闭 |
| `mixed_port` / `controller_port` | `7891` / `9091` | 混合代理端口 / 内核 API 端口 |
| `system_proxy` | `true` | 启动后接管 Windows 系统代理 |
| `mode` | `rule` | `rule` / `global` / `direct` |
| `delay_interval_min` | `20` | 延迟刷新间隔，`0` = 关闭 |
| `auto_best` | `false` | 定时切到最快节点（会覆盖手动选择） |
| `heal` | `true` | 当前节点失效自动换 |
| `dns_guard` | `true` | 本机 DNS 兜底 `127.0.0.1:53` |
| `scene_auto` | `true` | 给带 `group.auto` 的场景建「XX 自动」子组 |
| `ai_api_enabled` | `true` | AI 接口总开关 |
| `ai_api_level` | `full` | AI 权限上限 `read` / `write` / `full` |
| `ai_api_token` | 自动生成 | AI 接口 token（32 位，重置会换新） |
| `ai_sticky` | `true` | 出口守护：锁了 IP 的档案只允许换到同一个出口 IP 的节点 |
| `ai_probe_interval` | `600` | AI 服务探针间隔（秒，夹在 120~3600） |
| `ai_purity_floor` | `60` | 新建档案的默认纯净度下限 |
| `ai_view` | `simple` | 面板视图：`simple` 卡片 / `pro` 表格 |
| `ai_port_base` | `17891` | 每个 AI 档案一个专属代理端口的起始值 |
| `ai_drift_alert` | `true` | 出口 IP 变了要不要弹通知 |
| `auto_update` / `update_repo` | `true` / `ayuanjc/VPNTray` | 更新检查 |
| `ocr_bridge` | `true` | 托盘内守护 OCR 桥（端口没人听就拉起） |
| `ocr_bridge_port` / `ocr_bridge_dir` | `8791` / 空 | 桥的端口与目录（空 = 自动找 `server.mjs`） |
| `ocr_bridge_interval` | `30` | 自检间隔（秒，最小 10） |
| `campus_enabled` / `campus_provider` | `false` / `auto` | 校园网守护与门户类型 |
| `campus_interval` | `30` | 校园网探测间隔（15~600 秒） |

> `steam_*` / `github_*` 等场景键在 2.5.9 起废弃，只在首次把老配置迁移成
> `data/modules/*.json` 时读一次；之后一切以模块文件为准。

---

## 9. 常见问题

### 9.1 火绒 / 360 / 电脑管家 拦住系统代理

表现：控制台「系统代理」是关的、日志刷 `[WinError 5]`、浏览器仍然直连。

1. 安全软件 → 信任区 / 白名单 → 添加 `VPNTray.exe`
2. 还在拦就进「系统防护 → 自定义规则」，给 `HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings` 放行写入
3. 确认放行：控制台点一次「系统代理」开关，看日志是否出现 `系统代理已开启 -> 127.0.0.1:7891`
4. 已经断网了：进「扩展 → 断网急救」点「一键体检」，系统代理那一条会告诉你是「没人监听」还是「被改走」

### 9.2 网页全打不开，但托盘显示已连接

按顺序看「断网急救」三项：网关是否通 → 域名解析是否通 → 直连 204 是否通。
网关不通 = 本地链路问题；网关通但域名不通 = DNS 被改坏；都通但代理不通 = 内核或系统代理的问题。

### 9.3 日志里「订阅的 fake-ip-range 不是保留地址段」

这不是报错，是护栏。有些机场订阅写着 `fake-ip-range: 28.0.0.1/8`，
而 `28.0.0.0/8` 是真实公网段，拿它当虚拟 IP 池会让半个互联网解析异常。
程序只接受 `198.18.0.0/15` 和 `100.64.0.0/10`（前缀不宽于 /16），不合规就回退 `198.18.0.1/16` 并记 WARNING。
同类警告「订阅开启了 dns.ipv6，但本机没有 IPv6 出口，已关闭」同理，都不用管。

### 9.4 双击图标没反应 / 托盘里没有

看 `data/logs/app.log` 最后几行。常见两种：单文件版被杀软卡在解包，换 onedir 版；
或安全软件把进程挂起，加白名单后重启。

### 9.5 AI 面板全红 `cannot resolve` / `local name resolution failed`

Node / c-ares 不吃系统代理也不吃 hosts，只认系统 DNS。到「扩展 → 本机解析」打开兜底，
它就是 `127.0.0.1:53` 的本地解析服务。

### 9.6 Windows 拦了一句「Windows 已保护你的电脑」（SmartScreen）

这行提示不是杀毒软件的结论，是「这个 exe 没有数字签名、下载量还不够多」，Windows 拿不准，先拦一下。共三种处理方式，从省事到彻底：

1. **解压之前先解锁 zip**（推荐）：右键下载到的 zip → 属性 → 最下面勾「解除锁定」→ 确定 → 再解压。标记不会传给解压出来的文件，双击 exe 就不再弹。
2. **已经解压了**：双击包里的 `解除锁定.cmd`，它对本目录跑一遍 `Unblock-File -Recurse`，等价于对每个文件做第 1 步。
3. **点「更多信息」→「仍要运行」**：只对当前这个文件生效，下次换版本还会弹。

想确认文件没被人替换过，对着包里的 `SHA256SUMS.txt` 核一遍：

```powershell
Get-FileHash .\VPNTray.exe -Algorithm SHA256
Get-FileHash .\bin\mihomo.exe -Algorithm SHA256
```

彻底消掉这个提示只有一条路：买代码签名证书（OV 约千元/年，EV 一次性几千且要硬件令牌）并在 release.ps1 里加 `signtool sign`。没有证书时，程序自己能做的上限是「启动后把目录里所有文件的 Internet 标记清掉」（`ui_native.unblock_tree`），但那是拦完以后的事了。

### 9.7 同时开着别的代理软件

它们会抢同一套东西：系统代理注册表、PAC、TUN 虚拟网卡。控制台「扫描代理冲突」会列出
系统代理状态、其他代理进程、Up 状态的 TUN 网卡，然后三个按钮分别处理（每一步都弹确认）：

| 按钮 | 做什么 | 影响 |
|---|---|---|
| 关闭系统代理 | `ProxyEnable=0` 并删掉 `ProxyServer` / `AutoConfigURL` | 立刻走直连 |
| 结束冲突进程 | `taskkill` 列出来的进程 | 会关掉你别的代理软件 |
| 禁用 TUN 网卡 | `Disable-NetAdapter` | 需要管理员 |

自己的进程和 mihomo 永远排除在列表外；清系统代理时会把「系统代理」开关一起记成关闭，
否则健康看护 20 秒后又装回去。

---

## 10. 从源码运行 / 打包 / 测试

```powershell
python -m pip install pystray pillow pyyaml requests pywin32
python run.pyw                      # 直接从源码跑

pwsh -File build.ps1                # 单文件 exe（自己用；装了 GamePP 之类会崩的机器别用）
pwsh -File release.ps1              # onedir 发布包（给别人用，启动快、误报少）
python -m pytest tests -q           # 单元测试
```

- 版本号只有一个来源：`vpntray/webui.py` 的 `UI_VER`（`__init__.py` 与前端同步）
- `release.ps1` **必须用 PowerShell 7**（`pwsh`）跑：5.1 会把无 BOM 的 UTF-8 脚本按 ANSI 解析
- 产出 `release/VPNTray-<版本>-win64.zip`，不含任何订阅与你的设置，
  但带一份 `data/purity.json`（同名节点直接有分数）

启动参数：`--console` 启动后打开控制台、`--no-web` 不启控制台、`--pystray` 用备用托盘。

---

## 11. 更新日志

### 1.5.2 — 退出/断开时还原代理环境变量，不再“一退出就连不上网”

退出 VPNTray 只还原了 WinINET 系统代理；以前为 Claude Code / Codex 写进用户环境变量
（HKCU Environment 键）的 HTTP_PROXY / HTTPS_PROXY / NO_PROXY 还可能指着已经关闭的
127.0.0.1:7891。浏览器看起来正常，但 Node / Python / git / Codex 这类读环境变量的程序
全部连接死端口，用户看到的就是“一退出 VPNTray 就连不上网”。

- 退出程序（shutdown）、界面“断开连接”（power off）和命令行 down 停内核后，都会调用
  aienv.cleanup_on_exit() 还原代理环境变量：有备份就还原备份，没有备份就只删除指向本机
  mixed 端口的 HTTP(S)_PROXY / ALL_PROXY，不动用户自己的 7897 等本机代理。
- 如果旧版本曾把指向死端口的值当原值存进 aienv-backup.json，还原时会丢弃该值而不是原样
  装回去；备份损坏时也仍然只清理本机代理端口，绝不留下死代理环境变量。
- AI 页的环境变量提示补充：退出或断开 VPNTray 时会自动还原。
- 新增 tests/test_aienv.py 7 例（端口匹配、只清本机端口、备份还原、apply → 退出清理往返、
  损坏备份仍清理、App 退出钩子传 mixed_port）。

全量测试 525 passed、1 skipped。

### 1.5.1 — 修好 OCR 桥：从 1.3.0 起它就没自动拉起来过

1.3.0 给 OCR 桥加「拉起时摘掉代理变量」时，两个新函数被插进了 start() 中间，
真正拉起 node 的那段代码落到了 return 后面，再也执行不到。结果是：桥没在跑的时候，
start() 什么也不返回，程序启动时那一步直接报错，守护线程从来没起来过——
日志里每次启动都有一条「OCR 桥守护启动失败: cannot unpack non-iterable NoneType object」，
概览上「OCR 桥没起来」的「重启桥」按钮也拉不起来。

- 把拉起 node 的代码放回 start() 里；摘代理变量、等 /health 就绪的逻辑不变。
- 新增 3 个测试，走真实的 start()（以前的测试把它整个替换掉了，所以一直没发现）。

只影响装了 ocr-router 的电脑；界面、分流、内核都没动。测试 516 → 519 例。

### 1.5.0 — 界面重做：一眼看到连没连上、走的哪个节点

以前概览是四个一样大的方块，「连没连上」只是右上角一颗小胶囊，开关藏在侧栏最下面；
每张卡片长得一样，字偏小，看不出先看哪里。这一版只动界面，不动分流、内核和接口。

- 概览最上面新增连接状态卡：左边一句大字「已连接 / 正在切换 / 未连接」，配绿 / 琥珀 / 灰色；
  中间是当前节点和地区代码；右边「换节点」「断开 / 连接」两个按钮（断开照旧先确认）。
- 实时速率加了最近 1 分钟的下载 / 上传曲线；没连上时下面的数字压暗，不会误以为还在跑。
- 「遇到问题了？」三个入口加了图标；「需要你处理」整张卡着色、带感叹号，不会被略过。
- 新配色：靛蓝只表示「可以点 / 当前选中」，绿、琥珀、红只表示状态，其余都是中性灰；
  浅色、深色两套都重新调过对比度。字号整体上调一档，页面标题加大，圆角加大。
- 节点列表的延迟改成彩色胶囊（快绿、慢黄、很慢红），当前节点整行高亮。
- 样式表重写成一层：以前在旧样式上一层层叠的覆盖全部合并，每条规则只写一次。
- 修了一处浅色主题下几乎看不见的浅黄提示字。

测试 510 → 516 例。

### 1.4.3 — 要你动手的事收到一处，查完网站直接给下一步

普通用户不会挨页巡查：订阅更新失败藏在节点页角落、OCR 桥的红点在设置页、
「AI 组只剩一个节点」只写在日志里。查网站也只给 DNS 分路和逐跳的原始数据，
看完还是不知道该点什么。这一版只动操作逻辑，不动分流与内核。

- 概览新增「需要你处理」：没订阅、内核没跑、订阅失败 / 流量不到 5 GB / 7 天内到期、
  测速失败、当前节点没测通、别的代理抢了系统设置、AI 通道候选少于 2 个、
  AI 出口画像过期、OCR 桥没起来、校园网掉线、全局模式、有新版本 ——
  一行一件事，右边一个按钮直接办。没事时整张卡不出现。
- 修复页「查这个网站」先给一句结论（解析不出 / 被污染 / 连得上但走错出口 / 连不上），
  再给「设为直连」「去换节点」两个按钮。
- 直连白名单和查网站都认整条网址（https://x.edu.cn:8443/login?… → x.edu.cn）；
  一次粘多个（空格、逗号、换行隔开）只重建一次配置，认不出的单独列出来。
- 「使用须知」改用须知自己的修订号，不再每个小版本都重新点同意；以前同意过的不再打扰。
- 更新卡「已是最新版本」显示正在用的版本（以前会显示 GitHub 上那个更旧的号）。
- 没装 ocr-router 的电脑不起 OCR 桥守护，面板显示灰色「未安装」，不再报红、不再写日志。
- AI 独立通道候选少于 2 个时，在 AI 页和概览直接说明会怎样、该去加哪些地区的节点。

测试 497 → 510 例。

### 1.4.2 — 同一句话不再刷屏：一小时只说一次

用户导出的 app.log 2,061 行里 1,399 条是 WARNING，九成集中在一句话上：DNS 兜底每 60 秒
「连续 3 次探测失败（超时），重启一次」、OCR 桥每 31 秒「找不到 server.mjs」、AI 通道每
60 秒两条「探测失败（连续 1/2 次）」+「AI 组里没有其它可切节点」。真正的故障证据 ——
节点 154.94.230.166 全线 i/o timeout、校园网登录 204 复验不通、三个上游 DNS 全超时 ——
全被埋在下面，看日志等于没看。

- DNS 兜底：失败一次间隔翻倍（20→40→80…，10 分钟封顶），文案改成「第 N 次重启：
  上游可能整条不通」；连续失败只在第 1 次和每 5 次记一条 WARNING，探测恢复后复位。
- OCR 桥：同一句原因一小时内只说一次（其余降级到 debug），探测间隔同样翻倍退避。
  没装 Node 或路径配错这种「永远失败」不再每 31 秒刷一遍。
- AI 通道：连续失败计数不再被自愈清零（以前永远停在「连续 1/2 次」，看不出坏了多久）；
  前两次记 WARNING、之后每 10 次一条，其余 debug；自愈改为 10 分钟冷却一次，
  「AI 组里只有当前这一个节点」只提示一次，并说明该往哪儿加节点。

顺带修了两处测试基础设施：tools/test_updater.py 按 GBK 读 update.cmd（bat 头是
chcp 65001，必须按 UTF-8 读），以及新增 pytest.ini 把 testpaths 限定 tests/，免得
那个独立脚本在收集阶段 sys.exit 把整轮测试打断。测试 492 → 497 例。

### 1.4.1 — 交易通道那一整套撤了（不再做交易类场景）

1.4.0 及以前为了盯交易所链路，程序里带着一整套「交易通道」：每 60 秒自检出口 IP /
接口延迟 / 行情 WS / 域名有没有被投毒，交易域名单独走代理 DoH 兜底，生成器把两个交易根域
写进 nameserver-policy，体检里还单列一项交易域名解析（反投毒），出问题弹托盘通知。
这类场景不再跟进，所以整套撤掉，不留开关：

- 删交易通道守护模块（508 行）与它的启动 / 停止接线；aiops 的 trade.status 工具、
  /api/state 的 trade 字段同时去掉（AI 工具 37 → 36）。
- 删 dnsguard 的交易域名 DoH 兜底与 set_doh_proxy；生成器不再写两个交易根域的
  nameserver-policy（订阅下发的 policy 仍照旧丢弃）。
- 删体检里的交易域名解析（反投毒）项和 netdoctor 里整段投毒判定：体检 13 → 12 项，
  13 个修复动作不变。
- 界面里拿交易所域名当示例的输入框、toast、hosts 卡片分支统一换成 example.com 或直接去掉。
- 设置里两个交易守护键，以及 data/settings.json 里六个历史键，一并清掉。

升级后第一次启动会重建配置，data/config.yaml 里的交易根域 policy 随之消失
（订阅规则集自带的那批域名规则与本程序无关，仍在）。测试 529 → 492 例，
差额是删掉的 37 个交易相关用例。
### 1.4.0 — AI 出口锁定：让一个 AI 账号在服务端看起来「一直是你」

> 本版同时把界面重排成六页（概览 / 节点 / 分流 / AI / 修复 / 设置），发布说明见 `release/notes-1.4.0.md`。

1.3.1 解决的是「某个域名走错线路」。这一版解决另一个问题：**同一个 AI 账号在
几天里从十几个国家的 IP 登录** —— 在服务端看来这就是共享号，轻则降智、重则封号。
而这恰恰是代理软件默认会制造的结果：节点哪个快切哪个，出口 IP 跟着跳。

真正要钉住的东西不是「节点」，是**出口 IP**
-------------------------------------------

第一版按「永久锁定某个节点」设计，很快就撞上现实：同一个机场的多条线路经常共用
一台落地机 —— 换节点其实不换 IP，服务端眼里毫无变化，但「锁节点」会把这种完全
安全的切换也禁掉，用户只感到「节点挂了却不让我换」。

所以粘性粒度改成出口 IP：

- 遍历所有节点实测真实出口，把「同一个 IP 的节点」聚成一个池（**出口画像**）
- 锁定 = 钉住这个 IP，之后允许在同池内任意换节点，**出池即拒**
- 节点死了在同池里热切（`heal_same_ip`），池全死了才报警

四层门槛
--------

| 层 | 判定 | 数据来源 |
| --- | --- | --- |
| 连通 | 这个地区能不能连上服务 | `hotspot.is_blocked_region` + 服务实测 |
| 信誉 | 出口是不是被标记成机房/Tor/滥用 | One-IP `trust_score`（1.3.x 已有 `purity.py`） |
| 一致性 | 换节点有没有换 IP | 出口画像（新增） |
| 自洽 | 时区/语言/中转域名跟出口国打不打架 | `disguise.py` 指纹 + `ANTHROPIC_BASE_URL` 检查 |

第四层容易被忽略但最致命：出口在纽约、系统时区是 UTC+8，比「出口国家不对」
更像异常（`vpntray/disguise.py:217`）。环境检查会把它列成「建议」，一键对齐时区
（原值记下来，随时可还原）。

新增的模块
----------

| 文件 | 职责 |
| --- | --- |
| `vpntray/ai_exitmap.py` | 逐节点实测出口 → 按 IP 聚类；`pool` / `ip_of` / `rank_pool` / `freshness` |
| `vpntray/aiprobe.py` | 五态服务探针（ok / challenge / region_blocked / rate_limited / tls_blocked / unreachable）+ 带 IP 的缓存 |
| `vpntray/aiconsist.py` | 环境自洽四项（时区 / 语言 / 字体 / 中转域名），block-warn-info 三级 |
| `vpntray/aiaccounts.py` | 档案 CRUD、锁/解锁、池刷新、同 IP 热切、漂移日志 |
| `vpntray/aisticky.py` | 编排层：巡检节流、漂移告警、重建时独占内核 |

配置生成侧（`configgen.py`）：每个档案一个 `AI-<id>` 选择组（成员限定在锁定的
IP 池内）+ 一个专属 mixed 端口（`ai_port_base` 起），服务域名只在「该服务只有
一个启用档案」时才插规则 —— 两个账号同服务却插同一条规则，等于把 A 的流量送给
B 的出口，这种情况宁可 warn 也不猜。

界面
----

- **简单视图**：一张卡片一个账号 —— 「能用吗」（服务探针）、「出口锁了吗」、
  「还能换吗」（同 IP 池里有几个节点）、「199 次漂移记录」。
- **专业视图**：档案表（id / 组名 / 锁定 IP / 池 / 绑定节点 / 30 天漂移）、
  出口画像表、探针明细。
- 面板里有「新建档案 / 锁定当前出口 / 解锁 / 重建画像 / 环境检查」。

![简单视图：一个账号一张卡片](docs/screens/ai-lock-simple.png)

![专业视图：档案表 + 画像 + 探测明细](docs/screens/ai-lock-pro.png)

> 截图来自 `tools/ui_mock.py`：它把**真实的 /api/state** 和编造的档案数据拼起来喂给
> 面板，所以能在不影响你实际网络的情况下检查布局与渲染 —— `python tools/ui_mock.py 18792`

**出口画像怎么建**（两个脚本配合，全程不碰主通道）：

```bash
python tools/exitmap_kernel.py start    # 起独立 mihomo：混合 17891 / 控制 19091，改端口、关 tun、去 listeners
python tools/exitmap_scan.py            # 遍历主组节点 → 测出口 IP → 按 IP 聚类 → 写 data/ai_exitmap.json
python tools/exitmap_kernel.py stop
```

为什么不在主实例上跑：App 自己的健康验证/测速也会切同一个 selector，两套流程交错，
测出来全是半切换窗口的噪声（实测 55/55 假失败）。实测独立内核跑法：55 节点 / 38 个出口 / 116 秒 / 0 失败。
扫描结束会自动切回扫描前的那个节点。
> 然后开 http://127.0.0.1:18792/ 。

三条硬规矩
----------

1. **画像必须独占运行**：上一版在正在用的实例上遍历节点，App 自己的「验证节点」
   在抢同一个 selector —— 55 个节点全失败，全是假阴性。现在重建会先拿内核独占锁，
   跑完切回原节点再放锁，并且面板上明说「这期间不要手动切节点」。
2. **空池不建组**：`modules.py:263` 早就记过教训 —— mihomo 遇到引用不存在的组
   直接起不来。所以池子是空的就不生成 `AI-*` 组，也不给它端口，只 warn。
3. **探针不带凭据**：只打公开的 `/cdn-cgi/trace` 与首页，绝不拿用户 key 去试 ——
   那等于把账号主动送进风控样本。

顺手加固的两处
--------------

- `kernel.py` 启动前自检（`_polish_config`）：rules 里指向不存在策略名的一条就足以
  让内核整份 fatal，表现出来是「所有节点全挂」。现在每次启动前把悬空策略改指主组，
  只在内核真的会遇到问题时才写文件。
- `subscription.py` 认得机场的软拒绝：订阅 200 但内容只有一个叫「使用的设备过多」的
  占位节点时，直接报「订阅里没有可用节点，多半是设备数超限」，不再把垃圾写进缓存。

适配市面上的机场
----------------

订阅是用户自己导入的，软件只负责「不管你从哪家机场来，都能读」。新增
`vpntray/sublinks.py` 把**分享链接格式**的订阅翻成 mihomo 节点 —— 以前这类订阅
直接报「订阅内容不是 YAML 字典」，而 v2rayN / Shadowrocket / NekoBox 半个世界
都用这个格式：

- 协议：`ss`（SIP002 / 旧版整串 base64 / `plugin=obfs-local` 与 v2ray-plugin）、
  `ssr`、`vmess`（含 ws / grpc / h2 / tls）、`vless`（含 reality + 指纹）、
  `trojan`、`hysteria2`（含 salamander 混淆）、`tuic`、`socks5`、`http`
- 细节按真实链接来：query 键统一小写（`allowInsecure` / `allowinsecure`、
  `serviceName` / `servicename` 两种写法都有人用，按原样取键会静默丢参数）、
  同名节点自动加 `#2`（mihomo 遇重名拒绝加载整份配置）、坏行只计数不影响其它节点
- **只给 proxies 不给 proxy-groups 的 YAML 也接受** —— 组本来由 `configgen` 按地区
  重建，一半机场只给节点
- 返回的是网页（`<html>`）时给出人话：「多半是订阅到期、链接失效，或者这个链接
  只认某个客户端的 UA」
- **UA 协商**：`clash.meta` → `v2rayN/6.31` → `ClashforWindows/0.20.39` 依次重试，
  但只在「格式不对」时换 —— HTTP 404 / 超时换 UA 只是白等，**账号级软拒绝更不能换**。
  后者是实测教训：同一个订阅在 `clash.meta` 下是 472KB YAML 全是「使用的设备过多」，
  换到 `v2rayN` 变成 688 字节的三条分享链接（同样全是占位），再换到
  `ClashforWindows` 返回 197KB / 3 个节点「不支持您的代理软件 / 请换用支持的代理软件 /
  官网地址」—— 前两个 UA 被正确拒绝，第三个却「成功」了，会把好配置覆盖成 3 个假节点。
  所以占位词表补了这三种，并把「没有可用节点」从换 UA 的理由里去掉
- **订阅挂了自动顶上**：当前订阅拉不动（0 字节 / 软拒绝 / 网页 / 到期）时，自动试
  列表里其它订阅（最多 2 条）并提示切到了哪一条。这条对应 2026-11 那次真实事故：
  机场对账号做设备数软拒绝，订阅照样 200，只回一个「使用的设备过多」的假节点，
  旧版只写了个 `sub_error`，用户对着「所有节点全挂」完全不知道该换订阅

出口质量硬门槛与 IPv6
--------------------

- `ai_purity_floor`（默认 60）作用在**AI 档案组**：出口信誉分低于门槛的节点不进池。
  三条刻意的取舍：**没测过的节点保留**（未知不等于差）；**全被剔光就整体回退**
  （组消失＝listener 没有＝档案功能失效，宁可用低分节点）；**只影响 AI 组**，
  普通浏览不受限。
- **IPv6 出口不进 AI 池**：真机实测 55 个节点里有 3 个出口是 IPv6。地址族一变，
  多数风控当成「另一台设备」，比换一个好 IP 还糟。画像会把它们标出来
  （面板显示「N 个 IPv6 出口（不进 AI 池）」），锁到 v6 出口时建组会 warn，
  巡检发现当前出口是 v6 会按 IP 去重提醒一次。

**测试**：358 → **528 例通过**。新增 `tests/test_ai_core.py`（画像聚类/探针矩阵/环境自洽）、
`tests/test_ai_profiles.py`（档案 CRUD/锁/热切/漂移/配置生成）、`tests/test_ai_routes.py`
（11 条路由契约）、`tests/test_aiops_ai.py`（AI 工具注册与参数收敛）、
`tests/test_sublinks.py`（9 种分享链接 + UA 协商）、`tests/test_ai_quality.py`
（信誉门槛三态与 IPv6 判定）。

---

### 1.3.1 — 直连白名单：让「这个网站永远直连」不再是一次性的

起因很具体：某学校的门户 `zcstzhihui.icu` 被分流到海外节点，TLS 直接被重置，
浏览器只报一句 `ERR_CONNECTION_CLOSED`，用户以为是自己网络坏了。当时是在
`data/config.yaml` 里手插一行 `- DOMAIN-SUFFIX,zcstzhihui.icu,DIRECT` 解决的 ——
但这份配置文件是**生成物**：订阅更新、改模块、升级都会重建一遍，那行规则下一次
就没了，问题过几天原样回来，而且没人会记得当初为什么多那一行。

**做法：白名单变成一个模块**

| 层 | 位置 | 说明 |
| --- | --- | --- |
| 存储 | `data/modules/direct-sites.json` | 一个固定 key 的模块（`kind=rule`，`group.target=DIRECT`，`order=1` 排最前） |
| 写入 | `modules.direct_add / direct_remove` | 域名归一（去掉 `*.`、前后点、转小写）、去重、上限 200 |
| 生效 | `app.direct_add → _rebuild_from_modules` | 落盘后重建配置并热重载内核，不用重启、不断连接 |
| 界面 | 修复页「直连白名单」卡 | 填域名 →「设为直连」；列表里每条都能「取消」 |
| 路由 | `POST /api/direct`、`/api/direct/add`、`/api/direct/remove` | `/api/state` 里带 `direct.domains`，面板每秒跟着刷新 |

三条硬规矩：

1. **只加域名，不加通配**：`*.example.com` 会被归一成 `example.com`，客户端写路径、端口、
   整条网址一律拒掉并给一句人话提示（`域名不合法：写 example.com 或 www.example.com`）。
2. **重复添加不重建配置**：白名单没变就不 reload 内核 —— reload 会让所有连接重连一次，
   不该为一次点到重试的点击付这个代价。
3. **删空就删文件**：最后一条删掉时整个模块文件一起消失，配置里不留空模块组。

**顺手修掉的一处真实误报**（`collect/kernel.py`）：内核 secret 配错时，原来把
`kernel_alive` 置成 `False`，引擎据此报 `critical` 级「内核没在运行」，headline 直接写
「内核没在运行」—— 而实际上内核活得好好的，只是拒绝了鉴权。现在这种情况只记
`kernel_auth=False`，不再被误报成内核崩溃（回归测试在 `tests/test_engine.py`）。

**测试**：新增 `tests/test_direct.py` 19 例（模块层 13 + 路由层 6），覆盖归一化、
非法域名、幂等、上限、停用状态、删空删文件、重建触发时机，以及三条路由的参数校验。
全量 358 例通过。

---

### 1.3.0 — 三个模块 + 独立 AI 页：先说清「谁管哪个域」

这一版不是堆功能，是把模块之间的逻辑收拾干净：一个域到底归谁、谁先谁后、
自动到底是排队还是测速。这些事以前散在代码里，用户只能靠试。

**1) 规则仲裁：一个域只归一个组**

生成配置时先「占坑」再写规则，同一个 `DOMAIN-SUFFIX` 被第二个模块声明时会跳过并记日志，
不再靠顺序掩盖重复。生成的顺序固定为九级：

| 优先级 | 规则 | 说明 |
|---|---|---|
| 1 | 内网 / 回环直连 | `LAN_RULES` |
| 2 | 模块的排除表 → `DIRECT` | 模块自己声明「这些子域我不管」 |
| 3 | AI 会话域 →「AI 稳定」组 | 只在 `ai_enabled` 打开时生成 |
| 4 | Google 模块域 | 已剔除 AI 占用的域 |
| 5 | 游戏模块域 | 一个「游戏加速」组 |
| 6 | Steam / GitHub 等其它模块 | 按 order |
| 7 | 国内补充规则 | 订阅里给的直连项 |
| 8 | 订阅规则 | 订阅自带的全部规则 |
| 9 | `GEOSITE,cn` / `GEOIP,CN` / `MATCH` | 兜底 |

四条硬约束：

- **一个域只属于一个组**：重复的第二个声明被丢弃，`app.log` 里能看到是谁抢的。
- **「AI 稳定」组的成员只能是节点名**，不许嵌套别的组 —— 组套组时界面上选中的出口不是真正的出口。
- **「自动」= `url-test` + `tolerance: 50`**：以前是 `fallback`，按名单顺序取第一个能通的，
  成员按地区排序，于是界面上写「自动」实际是排队，从不测谁最快。
- **全局模式会显式报警**：`mode=global` 时 mihomo 根本不看规则，所有模块组都在但一个包都不进；
  场景卡顶部会直说这件事，并给一个「切回规则模式」按钮。

**2) 九个游戏模块合成一个「游戏加速」**

Xbox / Epic / Battle.net / EA / Ubisoft / GOG / Riot / Rockstar / PlayStation 之前各是一个模块：
9 个 select 组 + 9 个自动子组堆在面板里，域名还两两重叠（`login.live.com`、EAC 反作弊既属 Epic 也属 Apex），
后建的那一组永远是死组 —— 切了没反应，还找不到原因。

现在启动时自动合并成一个模块（`order` 取最小值再减一，保证先占域），旧文件保留但写成
`enabled: false` + `merged_into: "games"`：想拆回某个平台，改 `enabled` 就行，不会丢配置。

**3) Google 模块收敛**

- 去掉 `DOMAIN-KEYWORD,googleapis`：它把 `services.googleapis.cn` 这类国内服务一起抢到日本节点。
- 去掉 `googleapis.com` 宽域，改成精确域（`notebooklm.google.com` 等）。
- 加排除表：`dl.google.com`、`dl.l.google.com`、`mtalk.google.com`、`cache.pack.google.com`、
  `safebrowsing-cache.google.com`、`ssl-google-analytics.l.google.com` 强制 `DIRECT`
  —— 这些是订阅本来就要直连的，之前被 `DOMAIN-SUFFIX,google.com` 抢走，那些 DIRECT 行成了死规则。
- 探针保留 `https://gemini.google.com/robots.txt`：`generate_204` 只说明 Google 边缘可达，
  有些节点 Google 通、Gemini 照样按地区拒绝。

**4) 独立 AI 页（第 4 个一级界面）**

`AI` 从工具页里独立出来，一页三张卡：AI 编程工具 / AI 通道 / AI 接口。
AI 通道与 AI 接口的界面没变，只是搬了位置；OCR 桥留在工具页（它与代理无关）。

**5) AI 编程工具：真正让 Claude Code / Codex 走代理**

模块分流只决定「内核把包送去哪」，管不到「程序有没有把包发给内核」。这些 CLI 不读 Windows 系统代理，
只认 `HTTPS_PROXY` —— TUN 关着、又没设变量的时侯，它们的流量是直连出去的，走哪个节点都与它无关。
（本轮线上就有一例：OCR 桥 502，根因是它拉起的 node 继承了带代理的环境变量，反而把阿里云 TLS 打断了。）

AI 页因此做三件事：

| 按钮 | 做什么 | 边界 |
|---|---|---|
| 测一条链路 | 每个已装的 CLI 各发一次 CONNECT + TLS，报「经代理通 / 直连通」 | 只读，不改任何设置 |
| 让它们走本机代理 | 把 `HTTPS_PROXY`/`HTTP_PROXY`（大小写四键）指到 `127.0.0.1:7891`，`NO_PROXY` 追加本地与 `.local` | 只写 `HKCU\Environment`，改前备份到 `data/aienv-backup.json` |
| 还原环境变量 | 按备份还原（没有备份时只删指向本机代理的键） | 不碰系统级变量、不写 PATH |

认得四个 CLI：Claude Code（`claude`）、Codex（`codex`）、Gemini CLI（`gemini`）、
Claude Code Router（`ccr`），另加 Antigravity。只查 PATH，不启动它们。

环境变量只对新开的终端生效：已经在跑的 Claude Code / Codex 要重开窗口。

**6) 顺手修的**

- `merge_games` 的幂等性靠 `normalize()` 保留 `merged_into` 字段 —— 少了它每次启动都会重复合并。
- AI 页从 `VIEW_ALIAS` 里摘掉 `ai` 别名（否则点 AI 会跳到工具页）。

**7) 老机器不用手动改内置模块**

`data/modules/*.json` 是首次运行物化出来的，改了定义只有新装的机器吃得到。1.3.0 给内置模块加了
`builtin_rev`：启动时如果磁盘上的版本更低（目前只有 Google 这一条），就按当前定义刷新「规则内容」——
`enabled` / `order` / `pinned` / 节点选择全部保留，已合并进别的模块的直接跳过。

真机上是这么撞出来的：`google.json` 还是旧的，`DOMAIN-KEYWORD,googleapis` 一直躺在生成的配置里，
界面上无论如何看不出异常。

测试 339 例（新增 9 例规则仲裁 + 6 例游戏合并 + 3 例内置模块刷新），前端 `node --check` 门禁仍在。

### 1.2.9 — 诊断卡多一行「对外身份」：打不开的是「你被判在哪」 |

Google、Gemini、Antigravity 这类服务，失败往往不是「网络不通」，而是外面把你判在中国大陆或香港：
同一台机器、同一个账号，换个干净节点就可能过，换回去又不行。以前的诊断卡只能告诉你「出口是 WLAN 172.34.x.x」，
看不到外面把你当哪个国家。这版把这件事做成一个按钮。

**诊断卡新增「看对外身份」**（`data-act="dg-egress"`）

| 按钮 | 回答什么 | 数据从哪来 |
| --- | --- | --- |
| 看对外身份 | 公网 IP、国家码、ASN、从哪条链路出去 | yuans_nd 1.15.0 的 `egress`（三个源交叉核对） |

探测顺序是 Cloudflare `cdn-cgi/trace` → ipinfo → ipify，任何一个成功就出结论；国家码优先取 ipinfo，
其次 Cloudflare 的 `loc`。「走哪条链路出去」这一项是必须的：Python 的默认 opener 会吃 `HTTP_PROXY` / `HTTPS_PROXY`
环境变量，不标出来就会把「环境变量里的代理」误当成「直连」，真机上差点因此误判 TUN 还在生效。

看到国家码是 **CN 或 HK** 时，卡片会用黄色标出来并补一句「Google、Gemini、Antigravity 这类服务会直接拒绝或降级，
换个日本 / 新加坡 / 美国的节点再试」；诊断内核那边同时会出一条第 22 条规则 `EGRESS_REGION_BAD`（medium，
fix = `ACT-SWITCH-NODE`），也就是「换节点」这个动作会被直接推荐出来。

**后端与接口**

- `vpntray/doctor.py` 加 `egress(app)`，透传 `yuans_nd` 的 `Service.egress()`。
- `vpntray/webui.py` 加 `POST /api/doctor/egress`（现在 11 条 `/api/doctor/*`），返回 `{ok, egress, doctor}`。
- 出口身份有 180 秒缓存：quick 体检不会被 6 秒超时拖住，deep 体检与按钮点击才真正去问。

**测试**

- `tests/test_doctor_host.py` 加 `FakeSvc.egress` 与 `test_egress_passes_through`；
- `tests/test_webui_doctor.py` 的 `ROUTES` 加 `/api/doctor/egress` 与 `test_egress_route`；
- 全量 **317 例**通过（上一版 315），前端 `node --check` 语法门禁仍在测试里。
### 1.2.8 — 加了「Google 反重力」场景；TUN 开着不再误报「系统代理没打开」

**出厂场景从 11 个变 12 个**，新的是 Google 全家桶，按你说的做成了独立场景：

| 名字 | 盖住的域 | 默认偏好地区 |
| --- | --- | --- |
| Google 反重力 | `antigravity.google`、`gemini.google.com`、`aistudio.google.com`、`ai.google.dev`、`generativelanguage.googleapis.com`、`cloudaicompanion.googleapis.com`（IDE 补全）、`google.com`、`googleapis.com`、`gstatic.com`、`googleusercontent.com`、`gvt1.com`/`gvt2.com`（客户端更新） | 日本 / 美国 / 新加坡 / 台湾 / 香港 |

为什么把 Google 放一堆里而不是只写 Antigravity：这个编辑器一口气要五个域——官网下载、账号登录（`google.com` 与 `accounts.google.com`）、Gemini 网页、AI Studio 后端、模型 API。少盖一个就表现为「能登录、一用就转圈」，比全都不通更难查。所以它和 GitHub 场景一样带**自动子组**（叫「Google 自动」，每 180 秒按探测结果挑活节点），节点池里死节点多的时候不用手动换。

**顺手修掉了一个 TUN 下的误报**（诊断内核 1.14.0 带到包里）：TUN 开着时，「一键体检」会报 `系统代理没打开`（medium）。这是错的：TUN 模式下系统代理**本来就应该关着**——两个同时开会让流量进 TUN 又被指回本地端口，软件自己开 TUN 时就会把系统代理关掉。现在采集先看出口：网卡名带 `meta/wintun/tun/tap/wg`，或 v4 源地址落在 `198.18.0.0/15`（内核 fake-ip 段），就认定 TUN 在导流，此时不产 `SYSPROXY_OFF`，只记 `probes.tun=1`。只看出口不看配置——内核配了 TUN 却压根没建出网卡时出口仍是物理网卡，那时该报的照报。

后端改动：`vpntray/modules.py` 的 `_LAUNCHERS` 追加 google 一项（`_launcher_builtins()` 自动展开成同形状场景）；自动子组名改成「标题第一段 + 自动」（原来只 replace「加速」，遇到「Google 反重力」会拼出「Google 反重力 自动」）。`yuans_nd/collect/net.py` 新增 `looks_tun()` 与 `TUN_IFACE_HINTS`/`TUN_SRC_NETS`，`collect/sys.py` 的 `collect()` 加 `tun_on` 参数，`service._tick_once` 先算出口再采集。

测试：315 例（新增 google 场景 1 例、诊断内核 TUN 降噪 6 例）。

```
# 想让反重力走日本：场景页 → Google 反重力 → 选节点（或留「Google 自动」）
# 只想验证是否盖住：系统代理开着时 http://127.0.0.1:7892/api/state 里看 groups
```
### 1.2.7 — TUN 真的能开了：补上 wintun.dll，修两个「假装成功」

1.2.6 及以前点「TUN」会返回成功、状态也显示已开，但内核 `/configs` 里 `tun.enable` 一直是 false，
网卡列表里没有 `Meta Tunnel`，游戏和命令行工具照旧不走代理。真机查下来是三个独立问题叠在一起：

| 问题 | 表现 | 修法 |
| --- | --- | --- |
| `bin` 里没有 `wintun.dll` | mihomo 在 Windows 建 TUN 就靠这个 DLL，缺了只会在内核日志里静默失败 | 源码 `bin/` 与安装目录都补上，`release.ps1` 打包时一起带（缺文件时打印黄字而不是崩） |
| `set_tun` 只改 settings，不重写 `config.yaml` | 内核重启读的仍是 `enable: false`，所以「设置改了、状态也变了、就是不生效」 | 重启内核前用当前订阅缓存重新生成并写入配置；没有缓存、没有 wintun.dll 都直接拒绝并回滚 |
| `configgen` 给 `enable` 不给 `auto-route` | 网卡建出来但不往里导流，等于白开 | `auto-route` 跟 `enable` 同进同退 |

**怎么用**：右键 `VPNTray.exe` →「以管理员身份运行」，再在页面上点 TUN。打包版没有独立 python，
所以提权只能靠重开程序（托盘里退出 → 右键管理员运行），不会自己弹 UAC。

**开成功的样子**（真机实测，2026-11-17）：

- 网络适配器里多出 `Meta | Meta Tunnel`；
- 默认路由多一条 `Meta metric=0 nexthop=198.18.0.2`；
- `ping 223.5.5.5` 16ms，`www.baidu.com` 直接解析成 `198.18.0.21`（fake-ip），HTTP 200 / 65ms，`generate_204` 204 / 114ms；
- 关掉 TUN 后这两条都消失，系统代理恢复可用。

顺带提醒：TUN 和系统代理不要同时开（会变成流量进 TUN 又被系统代理指回 7891），
所以 `set_tun(true)` 会顺手把系统代理关掉。

测试 311 例（新增 `tests/test_tun_mode.py` 6 例：`enable`/`auto-route` 同步、重写配置、无缓存拒绝、缺 DLL 拒绝、非管理员拒绝）。

### 1.2.6 — hosts 也会让你「打不开」

诊断卡加第五个按钮：**查 hosts**（`POST /api/doctor/hosts`，内核 `yuans_nd` 1.13.0 的 `nd hosts`）。

为什么单开一个按钮：`hosts` 是 DNS 之外的另一条解析路径。破解软件的授权屏蔽、广告拦截工具、某些加速器，都会把域名写死到 `0.0.0.0` / `127.0.0.1`。这时所有 DNS 探针都显示「解析正常」，但连接必然失败 —— 只看 DNS 永远解释不了这类现象。

界面上会列出黑洞映射（最多 12 条，可展开看全部）与两种分级：

| 情况 | 结论级别 | 说明 |
| --- | --- | --- |
| 其它域名被拦 | info | 自己拦广告是常态，报成故障就是噪音 |
| 没有黑洞映射 | ok 一行 | `hosts` 很干净，问题在别处 |
| 读不到文件 | warn 一行 | 权限或路径问题，不影响其它诊断项 |

只读：按钮不会改 `hosts`，要改走「一键体检」结论里的修复动作（`ACT-FIX-HOSTS`，带快照与撤销）。

**后端**：`vpntray/doctor.py` 加 `hosts(app)`；`vpntray/webui.py` 加 `doctor_hosts` 与路由 `/api/doctor/hosts`（诊断路由 13 条）。

**前端**：按钮 `data-act=dg-hosts`、`DG.hosts`、`dgHosts()`、`renderDoctor` 里按 blocks 上色渲染结论行与条目详情。

**测试**：`tests/test_doctor_host.py` 加透传与缺库两例；`tests/test_webui_doctor.py` 加路由一例。全量 305 例绿。

顺带修掉一个真问题：`webui.py` 里 `doctor_net` 的 `def` 行缩进在上一版被改成 4 空格，与同块其它 `def`（8 空格）不一致，`import` 直接 `IndentationError`；已恢复并复跑全量。
### 1.2.5 — 「连不上」到底是丢包还是被拒绝

诊断卡加第四个按钮：**丢包还是拒绝**（`POST /api/doctor/conn`，`yuans_nd` 1.12.0 的 `nd conn`）。

| 你看到的 | 意思是 | 该做什么 |
| --- | --- | --- |
| 对方回了 RST（`refused`） | 链路是通的，只是那个端口没人监听 | 服务没起、端口号写错，或那台机器换了端口 |
| SYN 无应答（`timeout` × 多个端口） | 握手包被中间设备或线路丢掉 | 校园网没认证、网关丢包、线路侧封禁 —— 在本机改 DNS 换浏览器都没用 |
| 没有到目标的可用路由（`unreachable`） | 本机没有可用出口 | 先点「看出口」，确认走的是哪张网卡 |
| 域名解析不出来（`dns`） | 还没走到 TCP | 先点「一键体检」看解析 |
| `open` | 三次握手成功 | 链路与端口都通，问题在应用层 |

界面上默认试 443 与 22 两个端口、各等 5 秒：只试一个端口时，「超时」可能只是目标丢 SYN；两个端口都收不到 RST，才说明整条出网被丢。探测只做 TCP 握手，连上就立刻断开，不发任何请求内容。

**后端**：`vpntray/doctor.py` 加 `conn(app, host, ports, timeout)`；`vpntray/webui.py` 加 `doctor_conn`（host 必填，ports 支持 `"443,22"` 或数组，timeout 夹 1–15 秒）与路由 `/api/doctor/conn`（诊断路由 12 条）。

**前端**：按钮 `data-act=dg-conn`、`DG.conn`、`dgConn()`（读 `#dgHost`，没填就提示先填域名），结论行按 verdict 上色并带「每个端口的结果」详情。

**测试**：`tests/test_doctor_host.py` 加 conn 透传与缺库两例；`tests/test_webui_doctor.py` 加 host 必填、ports 解析（`"443, 22,xx"` → 443/22）、数组入参三例。全量 302 例绿。
### 1.2.4 — 诊断内核 1.10.0：fake-ip 池按内核自己的配置判

这一版宿主界面没动，换的是包里的诊断内核（yuans_nd 1.9.0 → 1.10.0）。

**为什么值得一个版本**：以前判断「这是不是 fake-ip 假地址」靠的是社区约定的 `198.18.0.0/15`。内核把池改成别的网段（机场订阅里真出现过 `28.0.0.1/8` 这种写法），我们就漏判，于是把正常应答当成真地址，或者反过来把真地址当假地址放过。

**现在的取源顺序**（写在 `docs/05 §3.11`）：

| 顺位 | 来源 | 说明 |
| --- | --- | --- |
| 1 | 生成的 `data/config.yaml` 里的 `dns.fake-ip-range` | 宿主把路径传给诊断内核（`doctor.py` 的 `_config_path()`，文件不在就不传） |
| 2 | 配置 `fakeip_cidrs` | 默认 `["198.18.0.0/15"]`，可用 `nd configure --set fakeip_cidrs='["240.0.0.0/12"]'` 换 |
| 3 | 内置默认 | 前两条都读不到时才用 |

生效网段会写进 `status.fakeip_nets`，导出诊断包里也能看到「这次是按哪个池判的」——省得以后再为一句结论争论。

**为什么读文件而不问内核**：mihomo 的 `GET /configs` 只回端口、模式、TUN 这些，DNS 段（含 fake-ip-range）不在响应里。本机实测搜不到，所以读生成的配置是唯一可靠来源。

**没做的事**：`fake-ip-filter`（哪些域名不走 fake-ip）还没读；内核热重载配置后最多 60 秒才跟上；不写、不改内核配置。

**测试**：宿主 297 例、诊断内核 313 例全绿；新增 `tests/test_kerncfg.py` 21 例（抠值/引号/非法网段/IPv6/缺键、读文件、数组归一、配置校验、三级取源）。
### 1.2.3 — 诊断卡多一行「出口」：先看清从哪张网卡出去

多网卡（有线 + 无线 + 虚拟机网卡）、只剩 IPv6、网卡上根本没有地址——这三种情况会让 DNS 与连接结论全部变形。这一版先把这个前提摆出来：诊断卡顶部多一行「出口」，一个按钮「看出口」随时可查（后端来自 `yuans_nd` 1.8.0）。

| 位置 | 内容 |
|---|---|
| 一行摘要 | 网卡名 · v4 源地址 · v6 有没有 · 网卡总数；v4/v6 走不同网卡时显式标注 |
| 没 v4 | 整行降级成警告色，提示这台机器现在没有 IPv4 出口 |
| 报告里 | 诊断报告正文也多一行「出口：WLAN 172.50.86.61（v6 缺失）；网卡 45 个」，导出诊断包里一起带走 |
| 按钮 | 诊断卡按钮行新增「看出口」（只读探测，不需要管理员，也不发包） |

为什么值得单列：`yuans_nd` 1.8.0 同时把 fake-ip 的 `198.18.0.0/15` 从「黑洞地址」里摘出来了——以前把系统 DNS 指向内核、或路由器做 DNS 劫持拿到 fake-ip 时，会被误判成全链路投毒（critical）。现在只有「真地址与黑洞地址混着出现」才报投毒。

后端：`vpntray/doctor.py` 加 `net()`、`vpntray/webui.py` 加 `/api/doctor/net`（诊断路由现在 10 条）。测试 297 例全绿（新增 `test_net_passes_through`、`test_net_route`）。
### 1.2.2 — 抓完事件顺手进证据链

以前抓 10 秒事件只能看计数，报告里看不到它。现在抓完会把这段时间的 DNS 失败行折成事件并入证据链，再点「一键体检」，结论就带上了取证侧的证据（`yuans_nd` 1.7.0 的第 18 条规则 `DNS_LOCAL_FAIL`：同一域名失败 ≥2 次才报，修复建议是清 DNS 缓存）。

| 变化 | 说明 |
|---|---|
| 折算 | QueryStatus=0 丢弃；9003 → `DNS_NX`；其余非零 → `DNS_SERVFAIL`，原始状态码以十六进制进 `error` |
| 时间对齐 | etl 里是 UTC 7 位小数，截到 6 位再转本地时区；只留 60 秒窗口内、最多 50 条 |
| 界面 | 抓事件那行末尾显示「已并入证据链 N 条」，并弹一条提示让你再点一键体检 |
| 不想入库 | `nd etw --no-ingest` / `?ingest=0`，此时环形缓冲与结论都不变 |

顺手修的真问题：`kernel` 采集在 secret 不对时把 `kernel_alive` 留成 False，引擎据此给出 critical 的「内核没在运行」——把「配置错了」误导成「进程挂了」。现在能回 401 就说明进程活着，改判 `kernel_auth`，回归测试在 `tests/test_engine.py::KernelAuthTest`。

测试 295 例全绿（前端内联脚本仍过 `node --check`）。
### 1.2.1 — 诊断卡多了两个只读取证入口：对一下时间、抓 10 秒事件

结论不够用时，最常追问的两件事是「是不是我电脑时间不对」和「那一秒到底发生了什么」。这一版把碎片化的两类证据做成两个按钮（后端来自 yuans_nd 1.6.0）：

| 按钮 | 做什么 | 什么时候点 |
|---|---|---|
| 对一下时间 | 裸 socket 直连公共探测地址读服务器 HTTP `Date`，算出本机快多少/慢多少秒 | 证书报错、刚休眠唤醒、虚拟机恢复之后 |
| 抓 10 秒事件 | logman 抓 10 秒 `Microsoft-Windows-DNS-Client` + `Microsoft-Windows-TCPIP`，转 XML 后给出「按提供者计数 / DNS 查询总数与失败数 / 最慢的几条」 | 结论说「偶尔不通」但抓不到证据时 |

两条硬规矩：

- **时钟偏差 ≥300 秒时，证书类结论的置信度打 0.6 折**，why 里直接写「本机时间与服务器相差 N 秒」。证书没错但时钟错时，原来的报告会把人引向「换节点」这条错路。
- **ETW 要管理员就明说**：非管理员点「抓 10 秒事件」不会静默失败，也不会自己弹 UAC，而是给出一条可复制的命令（打包版提示「用管理员身份重开 VPNTray」——打包后的 `sys.executable` 是这个 exe，`-m` 跑不起来）。

后端：`vpntray/doctor.py` 加 `clock()` / `etw()` / `etw_cmd()`；`vpntray/webui.py` 加 `/api/doctor/clock` 与 `/api/doctor/etw`（秒数夹在 2–60）。前端诊断卡加两个按钮与两行渲染（时钟偏差行、ETW 摘要行带「最慢的查询 / 失败的查询」两个折叠块）。

顺手修的：`etw_cmd` 原先在打包版会拼出 `VPNTray.exe -m yuans_nd.api.cli …` 这种跑不通的命令，现在检测 `sys.frozen` 后改成提示重开程序。测试 295 例（新增 5 例：时钟透传、ETW 非管理员带命令、管理员直通、两条路由注册与秒数夹取）。
### 1.2.0 — 界面按「解决网络问题」重排：五页，两列，三个入口

旧界面是「按功能分页」：概览 / 节点 / 场景 / 扩展 / AI / 订阅 / 设置，七个并列项，进来先迷路。这一版按**用户要解决的网络问题**重排，页面从 7 个收成 5 个，卡片统一进 12 列网格。

| 新页面 | 装了什么 | 为什么这么放 |
| --- | --- | --- |
| **概览** | 当前节点 / 延迟 / 速率 / 连接数 + 「我遇到的问题」三个入口 + 快速操作 + 运行状态 | 第一屏回答「现在通不通」，并给出「我要干什么」的直达按钮 |
| **修复** | 诊断内核（结论 + 证据 + 修复 + 撤销 + 导出）在上，断网急救（逐项体检清单）在下 | 出了问题只有一页可去：先看结论，再看逐项 |
| **加速** | 节点（整行）+ 场景 / 模块（整行） | 都是在换出口。表格和行列表要整行宽度，硬塞半栏会把节点名、域名说明截断 |
| **工具** | 校园网 / 本机解析 / GitHub / OCR 桥 / AI 通道 / AI 接口，两列六卡 | 外围能力，不占主流程 |
| **设置** | 运行、维护、订阅列表、流量、更新、反馈、日志 | 配置与运维归一处，不再和功能抢导航 |

**概览页三个入口**（点了会跳到对应页面并直接开跑，不复制逻辑）：

- **上不了网，什么都打不开** → 修复页 + 一键体检；
- **只有某个网站 / 软件不通** → 修复页并聚焦域名输入框（填 `example.com` 点「DNS + 逐跳」）；
- **能上，但慢、卡、老是掉** → 加速页 + 测速全部节点。

**布局**：`.grid` 是 12 列，卡片用 `.c3/.c4/.c5/.c6/.c7/.c8/.c12` 声明跨度，≤1080px 全部落单列。三条规则定死，避免「半张卡空着」：

- **同期同高**：`align-items:stretch`，同一行的卡片一样高，说明行沉到底（`.grid > .card > .note{margin-top:auto}`），短卡下面不再留一块白。
- **宽度按内容给**：表格（节点）与行列表（场景 / 订阅）一律整行，硬塞半栏会把节点名、域名说明截断；只有按钮组、kv、小表单这些能并排的才进两列。
- **配对按实测高度**：工具页与设置页的卡片按渲染高度重新配对（校园网 367 ⟷ AI 接口 367、本机解析 240 ⟷ AI 通道 240、GitHub 163 ⟷ OCR 163；运行 404 ⟷ 订阅 404、维护 217 ⟷ 流量 217、更新 219 ⟷ 反馈 219），同一行的高度差从最大 257px 收到 0。

概览页收成三段整行（我遇到的问题 / 快速操作 / 运行状态），运行状态的 kv 在宽屏排两列——一列七个 kv 会拖出一屏空白。

**旧的深链接不会断**：`nodes/scenes/ai/subs` 走 `VIEW_ALIAS` 落到 `speed/tools/settings`，书签里存的老页面打开还是能到地方。

**顺手**：侧栏「修复」带数字徽标（本次诊断抓到几条，有 critical/high 时红字）；`Alt+1..5` 直达五页；`/` 跳到节点搜索框。测试 290 例（新增 4 条信息架构断言：只许五页、问题入口必须接线、网格跨度必须声明、旧链接必须别名）。

**诊断卡怎么读**：卡片里用分区小标题切开三种提问方式——「一键体检 / 深度诊断」（整体）、「只有一个网站不通？」（填主机名看 DNS 分路与逐跳）、「或者贴一段报错原文」（对着报错取证）；「一键体检」是主按钮（实心强调色），因为它是 90% 的人唯一需要点的。

![界面·概览](assets/screenshot-ui-home.png)

![界面·修复](assets/screenshot-ui-fix.png)

![界面·工具](assets/screenshot-ui-tools.png)

![界面·设置](assets/screenshot-ui-settings.png)

### 1.1.1 — 诊断卡多了「导出诊断包」：把现场带走

**内嵌的诊断内核升到 `yuans_nd 1.5.0`**。诊断卡上新增一个按钮：**导出诊断包**。

点一下会在 `data/doctor/exports/` 里生成 `nd-diag-<日期>-<时间>.zip`，解开是七件东西：`README.txt`（先看它）、`report.json`（结论与每条证据）、`detail.json`（指定域名的三路 DNS + 逐跳 + TCP）、`caps.json`（本机能力：是否管理员、ESTATS/DnsQueryEx/WFP/NRPT、系统 build）、`wfp.json`（WFP 过滤器聚合，需要管理员才有）、`events.jsonl`（最近 500 条事件流水）、`manifest.json`（逐文件 sha256）。

- **自动脱敏**：任何键名里带 token / secret / password / auth / cookie / subscribe / url 的字段，写盘前一律替换成 `<redacted>`；内核算密钥不会进包（真机导出后全文检索 secret，结果为 False）。
- **硬上限 5 MB、事件留最后 500 条**，超了直接报 `ERR-STORE-FULL` 而不是悄悄截断；打个包通常只有几 KB。
- **为什么要它**：诊断结论在用户机器上，用户说不清、你也看不到。把这几 KB 的包发给别人（或另一台机器打开），结论、证据、遍历路径全都在，不用远程连过去。

**后端**：`doctor.export()` 走诊断内核的 `service.export()`；新增路由 `POST /api/doctor/export`（`{host?, port?}`，带了 host 就把详细视图一起打进去）。前端按钮在诊断卡「最近事件」右边，结果直接显示在卡片下方的说明行。

**顺带**：诊断内核里 1.4.2 的 WFP 聚合（`nd wfp`，需要管理员）与 1.4.1 的降噪、时间窗、健康置信度 0.85 都随这次一起进包。测试 286 例。
### 1.1.0 — 内嵌诊断内核：从「哪个不通」到「为什么不通」

**「扩展」页多了一张诊断卡**：以前断网急救只告诉你哪项检查没过，现在能说清原因、给出证据、点一下就修。

> 本版 zip 内嵌解析器 `yuans_nd 1.4.1`；1.4.2 的 WFP 过滤器聚合（需要管理员）随下一个版本进包，源码仓库已可用。

- **一键体检**：两秒一轮采集，把「走代理的连接 / 解析结果 / 系统代理 / 内核状态」摊在同一张时间线上；结论分四档（正常 / 能用但有隐患 / 坏了 / 证据不足），带置信度。
- **贴报错**：把浏览器或程序里那句红字原样贴进去（比如 `Cannot connect to host example.com:443 ssl:default [None]`），只针对它取证，不再全盘扫。
- **指定域名取证**：填 `example.com`，同时看三路解析结果（系统解析器 / 公共 DNS / 内核），不一致的直接标出黑洞地址；再往下给逐跳到目标的每一跳与 TCP 握手结果。
- **每条结论都带证据**：结论下面能展开，看到的是真实事件（哪一轮、哪个域名、解析成了什么），不是编出来的理由；取不到证据就留空，不硬凑。
- **一键修复 + 撤销**：清 DNS 缓存、把系统代理接回 7891、切节点、重启内核都能从卡片上点；改过系统代理的 10 分钟内可撤销，撤销前会核对当前值有没有被别人改过。
- **需要管理员时会说明**：这类动作卡片上出现「以管理员执行（弹 UAC）」，点它才会弹一次 UAC，提权后的进程只跑这一个动作就退出；不点就一直是只读说明，不会偷偷提权。

**后端**：新增 `vpntray/doctor.py`——把 Yuan's Network Doctor 当库嵌进来（单向依赖，诊断内核不许反过来 import 宿主），懒启动（第一次点才起，托盘退出时停），内核地址与 secret 只在内存里传；配一个 `_Host` 只暴露 `restart_kernel()`，所以「重启内核」能动，「改网卡 DNS」这类没实现的能力会如实报「宿主不支持」。新增七条路由 `/api/doctor/status|diagnose|detail|events|actions|fix|undo`，`/api/state` 带 `state.doctor`。settings 新增 `doctor`（诊断卡开关）、`doctor_actions`（是否允许执行安全级动作）、`doctor_targets`（额外主动探测的域名）。

**打包**：`release.ps1` 增加 `--paths ../network-doctor` 与 `--collect-submodules yuans_nd`，诊断内核随 exe 一起进包，用户机器上不需要装 Python 库。

**顺手修的三个真问题**（都在诊断内核里）：①两条采集线程同时跑会互相盖结果 → 加 tick 锁；②刚启动就诊断会因为环形缓冲还空着而永远给「采集不完整」→ 先采一轮再取快照；③两个上游返回不同 CDN 地址被当成故障，让结论长期停在「有隐患」→ 只记观测，rcode 互相矛盾才算不一致。

测试 283 例（新增宿主适配 13 例、路由 13 例）。

### 1.0.1 — AI 相关功能独立成页 + OCR 桥进出厂

**左栏多了「AI」**：AI 通道、AI 接口、OCR 桥搬到一起，成为一级页面。「扩展」页只剩断网急救、校园网、GitHub 链路、本机解析四件——都是「别的东西坏了」的时候才来的，不再和 AI 混在一起。

**OCR 桥卡片（新）**：`127.0.0.1:8791` 活着没有、模型名、已转张数、认字成功/失败、缓存命中，一眼看完。「重启桥」按端口找到真正在监听的 `node.exe` 结束再拉起——占用者不是 node（你自己起的服务）时拒绝动手并报进程名。右边开关控制托盘内守护：开了端口没人听就自动拉起，掉线自动补；关了只停自检，**不杀正在跑的 node**。

**`ocr-router` 变成出厂模块**：`OCR 桥 / 阿里云直连`，`kind: rule`，把 `dashscope.aliyuncs.com`、`aliyuncs.com`、`aliyun.com`、`aliyuncs.com.cn`、`aliyun-inc.com` 直连。换机器装完就有，不用手工建。

**播种逻辑改成「缺失即补」**：以前只有 `.seeded` 一个门闩，播过种的老机器永远不会拿到新增的出厂模块。现在多一份 `.seeded-keys` 清单——清单里没有的 key 才补，用户自己删掉的（清单里有）不复活。

**后端**：新增 `/api/ocr/status`、`/api/ocr/restart`、`/api/ocr/config`；`/api/state` 带 `state.ocr`；`ocrbridge` 新增 `kill(port)` / `restart(port)`（`netstat -ano` 找 LISTENING 的 PID，`tasklist` 确认是 node 才 `taskkill /F`）。

测试 257 例（新增 OCR 桥 15 例：端口反查、拒绝误杀、kill→start 顺序、真实 node 才动手、status 补 dir/pid、三条路由注册）。
### 1.0.0 — 版本号重编 + 校园网自动登录

**版本号从这里重编**：3.3.0 之后直接接 1.0.0。原因很直白 —— 一路上每次都是「再修一点」就加个次版本，数字越堆越高，跟成熟度已经没关系了。历史标签（v2.5.8 … v3.3.0）原样保留在 GitHub 上；从这一版起按新线走 1.x。检查更新遇到「远端标签比本机小」会多说一句原由，不会假装「已是最新」。

**新功能：校园网自动登录（扩展页 → 校园网）**

| 门户类型 | 怎么认 | 登录方式 |
| --- | --- | --- |
| Dr.COM | 地址或页面里有 `drcom`、城市热点 | `GET /drcom/login?user_account=,0,学号&user_password=…&wlan_user_ip=…` |
| 深澜 srun | `srun_portal`、深澜 | `POST /cgi-bin/srun_portal`，密码 `{BASE64}` 编码 |
| 华为 / H3C ePortal | `eportal`、`portal.do` | `GET /eportal/portal/login`，两种账号格式各试一次 |
| 通用表单 | 认不出就走这条 | 抓门户页第一个带 password 的 form，按字段名启发式填了提交 |
| 自定义 | 用户自己贴的地址 | 模板里的 `{user}` `{pass}` `{ip}` `{mac}` `{portal}` 会被替换 |

- 探测用 `http://connect.rom.miui.com/generate_204`：没认证时会被门户劫持，看 `Location` 就知道认证页在哪，不需要预先知道地址。
- 守护线程每 30 秒（夹在 15~600 之间）看一眼；只有「被门户劫持」才动手登录，真断网不动手（登也登不上）。失败退避 30 → 60 → 120 → 300 秒。
- 登录成功后三件收尾：清 DNS 缓存、把因为没认证而让路的系统代理接回来、网关变了就重启内核。
- 要验证码的门户会被识别成 `need_manual` 并停手，提示手动登录一次，不会每 30 秒刷一遍把账号刷锁定。
- 密码存 `settings.json` 的 `campus_pass`，写盘前 DPAPI 封装；日志里只出现账号，模板 URL 里的密码打码。

参数都在扩展页：认证方式下拉、学号、密码、认证页地址（可留空）、自定义模板、自动重登开关、间隔。AI 侧新增 `campus.status`（read）、`campus.login`（write）、`campus.config`（write）。

接口：`POST /api/campus/save`、`POST /api/campus/login`、`POST /api/campus/detect`；状态在 `/api/state` 的 `state.campus`。

测试 218 → 240 例（`tests/test_campus.py` 22 例：门户识别、表单解析、Dr.COM 报文、验证码分支、模板替换、守护退避、登录后收尾）。

### 3.3.0（旧编号）— 游戏平台全家桶：Xbox / 微软商店 + 八家启动器

之前只有 Steam 和 GitHub 两个场景，其它启动器全靠订阅自带的「微软服务」等组，
而那个组默认是 **DIRECT**（直连国内出口）。结果就是：微软商店能打开但下载和登录时好时坏，
Xbox App 登录卡住、云存档同步失败，Epic / EA / 育碧第一次登录转圈。

3.3.0 把「游戏平台」做成一等公民：每个平台一个模块、一个策略组、一条探测地址。

| 模块 | 覆盖 | 出口策略 | 探测 |
| --- | --- | --- | --- |
| Xbox 加速 | xboxlive / xboxab / xbox.com / Xbox 商店 mp.microsoft.com / dl.delivery 下载 / 微软账号登录 | 香港 → 日本 → 新加坡 → 台湾 → 美国 | xsts.auth.xboxlive.com |
| Epic 加速 | epicgames.com / 商店 CDN / 虚幻引擎 / EAC 反作弊 | 香港 → 日本 → 新加坡 → 台湾 → 韩国 | www.epicgames.com |
| 暴雪战网加速 | battle.net / blizzard.com / 国服 blzstatic.cn / 下载 CDN | 香港 → 台湾 → 日本 → 韩国 → 新加坡 | www.blizzard.com |
| EA 加速 | ea.com / origin.com / EA app / EAC 组件 | 香港 → 日本 → 新加坡 → 台湾 → 美国 | www.ea.com |
| 育碧加速 | ubisoft.com / Ubisoft Connect / ubi.com / uplay | 香港 → 日本 → 新加坡 → 台湾 → 欧洲 | www.ubisoft.com |
| GOG 加速 | gog.com / GOG Galaxy / gogcdn 下载 | 香港 → 日本 → 新加坡 → 台湾 → 欧洲 | www.gog.com |
| 拳头加速 | riotgames / riotcdn / LOL / 无畏契约 | 香港 → 台湾 → 日本 → 新加坡 → 韩国 | www.riotgames.com |
| Rockstar 加速 | Rockstar Launcher / GTA / 大镖客 / Social Club | 香港 → 日本 → 新加坡 → 美国 → 欧洲 | www.rockstargames.com |
| PlayStation 加速 | PS App / PSN 商店 / playstation.net | 香港 → 日本 → 台湾 → 新加坡 → 美国 | www.playstation.com |

几个细节：

- 每个组都自带「XX 自动」fallback 子组（interval 180s、timeout 3000ms），节点池里死了几个也不会整个平台打不开；想固定只用某个节点，在场景页的下拉里选一个就是钉死。
- 平台规则插在订阅规则**之前**，所以「微软服务 = DIRECT」不会再把这些域名抢走直连。
- Windows Update（windowsupdate.com）仍然直连，没有被卷进来 —— 系统更新走代理只会更慢。
- 出厂场景从 2 个增加到 11 个，只在首次运行（`data/modules/.seeded` 不存在时）物化；已经装过的用户不会被追加，需要的话用「新建模块」或重置内置模块。
- 新装用户第一次启动就有这 11 个模块，不用手写 JSON。

**Xbox 主机（同网段的实体机）还差一步**：主机不经过 PC 的 7891，只有 PC 开 TUN 并让主机把网关指向 PC 才吃得到代理。当前 TUN 需要管理员权限启动，非管理员启动时开关会提示「内核重启失败」。PC 上的 Xbox App / 微软商店不受这个限制。

测试：218 例（新增 `test_builtins_seed_once` 断言 11 个场景齐全且都能通过 validate）。

### 3.1.0 — 每个耗时任务都有真进度条

以前点了「测速全部节点」「纯净度 · 全部」「带宽测速」「下载并安装」，界面上只有一句
「正在执行：12 / 28」，或者干脆一条不动的细线，看着像卡死。现在这几个动作都在
**按钮下面**直接给出进度条 + 百分比 + 当前在测哪个节点，轮询也会自动提速到 700ms 一轮。

- 延迟测速改成逐节点并发测（12 路），每完成一个节点报一次进度：不是假动画，数据是真的；
  节点列表为空（刚启动还没拉到订阅）时才退回内核一次性测整组，那时只显示阶段文字。
- 纯净度 / 带宽测速：进度条下面写「检测 17/28 · 香港WAP-优化2」，百分比来自真实计数。
- 更新：按字节算的百分比，同时显示 `下载安装包 · 12.4 / 66.8 MB`，下载转校验/解压时阶段名会变。
- 跑完停在 100% 一秒再收起，不会一闪就没；同一件事在概览页和节点页各有一条，一起动。
- 有任务在跑时轮询 700ms 一轮（空闲仍 1800ms，连续失败仍按 2→30s 退避），设置页也能实时看到更新进度。
- 测试从 193 例加到 194 例（新增进度条接线断言：五条进度条、renderProgs、700ms 提速、百分比文字）。

![测速进度](assets/screenshot-progress.png)


### 3.0.2 — 全量审查后的加固版（无新功能，只修坑）

对着 16k 行代码做了一遍逐文件审查 + 五个并行代理复核，修掉 7 条会导致功能不可用的缺陷和
约 30 条隐患，全部有测试兜底（pytest 176 例）：

- **TUN 一直开不起来**：restart_kernel() 以前返回 None，set_tun() 里 ok = restart_kernel() 恒假，每次都被判成失败并回滚。现在只有端口真的起来才返回 True，抢不到工作锁单独用 state["kernel_skip"] 标出（不再冒充失败）。
- **非 select 模块规则全丢**：configgen 以前按 type=="select" 重算场景开关，url-test / fallback / load-balance 模块的域名规则一条都不插。现在用 _scene_groups() 的真实结果。
- **断网急救的 DNS 修复 100% 失败**：解析 netsh interface show interface 的正则按「接口 + 网卡名」两列写，实际输出是四列（Enabled Connected Dedicated WLAN），永远匹配不到网卡名。改成按词解析，中英输出都认，Get-NetAdapter 优先、netsh 兜底。
- **hosts 修复会污染文件**：以前 open(path, "w") 截断重写、一律按 UTF-8 读，GBK 的 hosts 会被写坏。现在先探测编码（utf-8-sig → utf-8 → gbk，全失败只报告不写回）、原子写（tmp + fsync + os.replace）、保留原权限位。
- **系统代理备份被自己覆盖**：netguard.wipe_system_proxy() 以前拿一份空备份覆盖用户的原始代理设置，清一次就永久丢失。现在只走 sysproxy.freeze_backup()；sysproxy.enable() 备份写失败直接抛错、不接管。
- **存储型 XSS**：节点名来自订阅（第三方可控），概览卡片拼接时没转义就进 innerHTML。现在全部走 esc()。
- **更新包校验**：非 API 路径以前 zip_sha256 恒为空且「无哈希就跳过校验」。现在按 <zip>.sha256 → SHA256SUMS.txt → API digest 的顺序找哈希，拿不到就拒绝自动安装（人工确认后可用「仍然安装」放行），下载后再校验一次；版本比较逐段数字（3.0.10 > 3.0.9），解压前卡总字节与单文件大小。
- **凭据加密**：settings.json 里的 controller secret 与 AI 接口 token 现在用 DPAPI 封装（前缀 dpapi:v1:，只有当前 Windows 账户解得开），文件权限收到仅当前用户（icacls）。
- **配置坏了不再全丢**：settings.json 整体解析失败时逐键抢救，能救回的订阅地址/节点选择继续用；字段类型不对先备份 settings.json.bad-<时间戳> 再回落默认值；旧的 steam_*/github_* 在模块物化后按 schema_version 清理。
- **并发与卡死**：AI 面板轮询失败会永久停更（旗标在 await 前就置位）已修，加了 12/30 秒超时、退避到 30 秒、切回标签页立刻刷新；托盘「重启内核」连点两次不再起两条线程；state["busy"] 不再当任务锁用（改用 _work_try / _work_done）。
- **界面与接口**：响应头补 X-Frame-Options / nosniff / Referrer-Policy / CSP；AI token 在 /api/state 里默认掩码，点「显示」才回传；断网急救可以异步跑（POST /api/net/diagnose/start），不再让转圈卡 6 秒。
- **数据目录不可写**：装到 Program Files 这类受保护目录时，data/ 自动退到 %LOCALAPPDATA%\\VPNTray\\data，状态里带 data_dir_fallback 供界面提示。
- 订阅层：base64 / URL-safe / GBK / BOM 订阅都能解；YAML 别名炸弹有上限；空 proxies、悬空策略组自动修复；缓存写失败不再谎报成功。
- 测速纯度：One-IP 探测走本地代理，不再有环境变量能把它指到别的站点。

### 3.0.1 — 检查更新说「未配置 update_repo」已修

- 更新仓库填错/留空不再是一句干巴巴的报错：`updater.normalize_repo()` 会把 `https://github.com/owner/name`、`owner/name/`、`owner/name.git`、`owner/name/releases/...`、前后空格统一收敛成 `owner/name`，非法字符或只填一半才报错，并说清该写什么。
- 概览页「检查更新」失败时直接给输入框 + 「保存并重查」：填完立刻写盘并重查，不用重启程序（`POST /api/update/repo`，参数 `{"repo":"owner/name"}`）。
- 设置页说明改成：仓库写成 `owner/name`，**留空 = 关闭检查更新**（以前这句只在代码注释里）。
- 测试从 62 增到 73：`tests/test_update.py` 覆盖 URL / 斜杠 / .git / 多级路径 / 非法字符 / 空值 / 保存后自动重查；`tests/test_single_instance.py` 覆盖互斥体判活与进程枚举。
- **顺手修掉的单实例竞态**：以前「杀掉旧进程 → 立刻双击新 exe」会起两个主实例（新实例看到端口全关，把正在启动的旧实例当成空壳直接接管），两套内核抢 7891，系统代理指谁看运气。现在 `run.pyw` 的接管分支先枚举 `VPNTray.exe` 进程：对方还活着就等它（最多 10 秒），只在自己独占时才启动。实测「并发双击两次」只留 1 个主进程 + 1 个窗口子进程。

## 3.0.0 断网急救 + 场景模块化收口

- **断网急救**：12 项体检、13 个修复动作、就地复检、报告可复制；四个 HTTP 端点 + 四个 AI 工具
- **hosts 修复**：备份 → 只删屏蔽行 → 补回标准 localhost → 按域名去重 → flushdns；
  `127.0.0.1 localhost` 不再被误判成屏蔽，自定义映射不动
- **动效**：切页左右滑动、卡片依次浮起、按钮按下回弹、开关弹跳、弹层缩放进入、
  长任务按钮转圈；全部只动 `transform/opacity`，并尊重 `prefers-reduced-motion`
- 修复「复制」在非 https 页面上静默失败（`navigator.clipboard` 不可用时退回 `execCommand`）
- 单元测试 62 个全绿

### 2.5.9 场景变成模块，AI 能直接操作它

- 场景从代码常量搬成 `data/modules/*.json`，面板可增删改，热重载
- `kind=rule` 支持「只插规则不建组」；组名冲突自动跳过并记日志
- `/ai/v1` 双端点、三级权限、token 鉴权，36 个工具

### 2.5.8 fake-ip 护栏

机场把 `fake-ip-range` 设成 `28.0.0.1/8` 时强制回退 `198.18.0.1/16`；
无 IPv6 出口时强制 `dns.ipv6=false`。

### 2.5.7 本机 DNS 兜底

新增 `127.0.0.1:53` 本地解析，救 Node / c-ares 的 `cannot resolve`。

### 2.5.6 修「点了没反应」

排除 setuptools / pkg_resources，避免 WMI 卡死时进程永久阻塞。

### 2.5.4 面板重写

侧栏分页、一屏一件事、自绘确认框，不再弹原生对话框。

### 2.5.0 GitHub 自动组 + 自检

五项链路自检、失败自动切出口、启动时对齐 git 的 http(s).proxy。

更早的版本（2.4 之前的拓扑图、地图、界面演化）见 git 历史。

---

## 12. 反馈与免责

「扩展」页里的反馈入口会收集版本、系统、节点数、订阅条数、当前节点和最近 200 行日志，
生成一份 markdown 存到 `data/feedback/` 并给出一条预填好的 GitHub issue 链接。

**日志在生成时已经脱敏**：订阅链接只留域名，节点 password / uuid 打码，
IPv4 留前两段、IPv6 留第一段，用户目录替换成 `%USERPROFILE%`。发之前自己先看一遍。

- 仓库：<https://github.com/ayuanjc/VPNTray>
- 问题：<https://github.com/ayuanjc/VPNTray/issues>

首次启动会弹使用协议（这是什么 / 你要负责的事 / 数据在哪里 / 免责 / 不同意怎么办），
必须点同意才能继续，同意状态按版本记录，升级后重新提示一次。

本软件不提供任何代理服务与订阅内容；使用者自行承担配置与使用带来的一切后果。
