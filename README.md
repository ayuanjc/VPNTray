# VPNTray

[![Latest Release](https://img.shields.io/badge/release-1.5.2-orange.svg)](https://github.com/ayuanjc/VPNTray/releases/latest)
[![Platform](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-blue.svg)]()

> 常驻 Windows 托盘的本地分流代理客户端：内置 mihomo 内核和网络诊断内核，提供订阅管理、规则分流、AI 出口锁定、校园网自动登录、系统代理管理与故障诊断。

[下载最新版本](https://github.com/ayuanjc/VPNTray/releases/latest) · [首次使用手册](首次使用.txt) · [设计文档](docs/)

![控制台概览](assets/screenshot-overview.png)

### 界面预览

**节点**

![节点](assets/screenshot-nodes.png)

**分流**

![分流](assets/screenshot-rules.png)

**AI**

![AI](assets/screenshot-ai-1.5.2.png)

## 项目简介

VPNTray 面向需要同时管理多个代理订阅、分流规则和 AI 编程工具环境的 Windows 用户。所有流量都经过本机 mihomo 内核，控制台、内核控制接口和诊断服务仅监听 `127.0.0.1`，不向外部提供服务。

- **本地优先**：订阅、配置、日志和测速数据保存在程序目录的 `data/` 下；程序不收集遥测数据。
- **单文件控制台**：全部前端在 `assets/index.html` 中，无需构建步骤或外部 Web 服务。
- **可诊断**：内置 `yuans_nd` 诊断内核，提供 12 项体检、13 个修复动作、证据报告和撤销机制。
- **可扩展分流**：通过 `data/modules/*.json` 描述域名、规则、网段和策略组，修改后热加载生效。

> **免责声明**：VPNTray 是本地网络与代理配置工具，不提供代理服务、节点、线路或订阅。软件中显示的节点、流量、套餐信息均来自用户自行配置的第三方订阅；请在遵守所在地法律法规及服务条款的前提下使用，风险由使用者自行承担。

---

## 主要特性

| 模块 | 能力 |
| --- | --- |
| 订阅与节点 | 多订阅并存，单订阅 / 合并模式；剩余流量与到期时间展示；节点延迟、纯净度、带宽测速与自动优选 |
| 规则分流 | 场景模块、直连白名单、AI 稳定通道；规则按优先级仲裁，热加载内核配置 |
| 系统代理 | 备份并接管 WinINET 系统代理；健康检查；退出或断开时还原系统代理及代理环境变量 |
| 生命周期管理 | 单实例锁、孤儿内核清理、内核崩溃自动重启、订阅自动更新、网络变化后恢复 |
| AI 能力 | AI 账号出口锁定（固定出口 IP 池）、AI 编程工具代理环境变量管理、AI 独立通道、AI 接口 |
| 诊断修复 | `yuans_nd` 诊断内核：DNS、hosts、路由、系统代理、内核、MTU、IPv6、代理冲突等检查 |
| 校园网 | 自动识别 Dr.COM / 深澜 / ePortal / 通用门户 / 自定义模板，掉线自动重登 |
| 辅助服务 | 本机 DNS 兜底 `127.0.0.1:53`、OCR 桥 `127.0.0.1:8791`、GitHub 链路自检、自动更新 |

---

## 系统要求

- Windows 10 / 11，64 位。
- 免安装包不依赖 Python；源码运行与打包需要 Python 3.12。
- 普通代理模式无需管理员权限。以下功能可能需要管理员权限：TUN 模式、修改网卡 DNS、禁用冲突 TUN 网卡。
- 程序目录需要可写；建议解压到不含中文和空格的路径（例如 `D:\VPNTray`）。

---

## 安装与快速开始

1. 从 [Releases](https://github.com/ayuanjc/VPNTray/releases/latest) 下载 `VPNTray-<版本>-win64.zip` 并解压。
2. 运行 `VPNTray.exe`，在首次启动页阅读并同意使用须知。
3. 打开控制台：`http://127.0.0.1:7892/`。
4. 进入「节点」页，粘贴订阅链接并添加订阅。
5. 回到「概览」页，确认连接状态为已连接并显示当前节点。
6. 若无法打开网页，进入「修复」页点击「一键体检」，根据结论和按钮继续处理。

### 启动参数

| 参数 | 说明 |
| --- | --- |
| `--console` | 启动后打开控制台 |
| `--no-web` | 不启动本地 Web 控制台 |
| `--pystray` | 使用备用托盘实现 |
| `--window` | 以独立窗口打开控制台（启动脚本内部使用） |

---

## 控制台

控制台为单页应用，共六个页面，可用 `Alt+1` 至 `Alt+6` 快速切换。

| 页面 | 功能 |
| --- | --- |
| 概览 | 连接状态、当前节点、实时速率曲线、需要你处理、常用操作、运行详情 |
| 节点 | 节点列表、地区筛选、搜索、测速、订阅管理、节点质量（纯净度 / 带宽） |
| 分流 | 直连白名单、场景 / 模块列表与编辑 |
| AI | AI 账号出口锁定、AI 编程工具走代理、AI 独立通道 |
| 修复 | 诊断内核一键体检、断网急救（12 项检查）、网站诊断、GitHub 连通性 |
| 设置 | 运行模式、系统代理、后台服务、校园网、更新、反馈、AI 接口、日志 |

### 概览

- 连接状态卡：显示是否已连接、当前节点、地区、延迟与一键断开 / 连接。
- 实时速率：最近一分钟上传 / 下载曲线、累计流量与活动连接数。
- 「需要你处理」：未添加订阅、内核未启动、订阅即将到期 / 流量不足、测速失败、节点异常、系统代理被修改、全局模式等问题会在这里统一提示并给出处理按钮。
- 常用操作：测试延迟、切换节点、运行体检等快捷入口。

### 节点

节点列表显示地区、名称、延迟与纯净度；支持按地区筛选、按名称搜索、按延迟 / 纯净度排序，支持单节点测速和全部测速。订阅列表支持添加、切换、删除、强制更新。纯净度结果会缓存在 `data/purity.json` 中。

### 分流

「直连白名单」用于始终直连指定域名，支持输入完整 URL（自动提取主机名）和批量粘贴；白名单保存在独立模块文件中，订阅更新和版本升级不会丢失。

「场景 / 模块」展示所有模块与策略组，可单独设置出口节点或自动选择。修改后立即重建配置并热加载内核。

### AI

- **AI 账号出口锁定**：记录账号对应出口 IP 画像和节点池，支持锁定 / 解锁、同 IP 节点热切换、漂移告警、环境一致性检查。
- **AI 编程工具走代理**：识别 Claude Code、Codex、Gemini CLI、Claude Code Router、Antigravity，并管理用户级代理环境变量。退出或断开 VPNTray 时自动还原。
- **AI 独立通道**：AI 会话域名使用独立的「AI 稳定」策略组，不与普通节点自动切换混用。

### 修复

- **一键体检**：调用诊断内核收集内核、系统、DNS 等证据并生成结论。
- **断网急救**：12 项逐项检查、13 个就地修复动作、可复制报告。
- **查网站**：解析排查、DNS 分路、逐跳结果及下一步操作建议。
- **GitHub 连通**：五项链路自检，必要时自动切换到可用出口。

### 设置

包括运行模式（规则 / 全局 / 直连）、系统代理开关、开机自启、本机 DNS 兜底、OCR 桥、校园网自动登录、自动更新、反馈导出、AI 接口配置和最近日志。

---

## 分流规则与模块

模块是分流配置的基本单位：一个模块包含一组匹配条件和目标出口。模块文件位于 `data/modules/<key>.json`，保存后立即重建 `config.yaml` 并热加载。

### 规则优先级

```text
局域网直连
→ 模块排除表（DIRECT）
→ AI 域名（AI 稳定组）
→ 各场景 / 规则模块（按 order）
→ 国内补充规则
→ 订阅规则
→ GEOSITE,cn,DIRECT
→ GEOIP,CN,DIRECT
→ MATCH,主组
```

同一类域名的规则在生成阶段进行仲裁：先声明的模块占用该域名，后声明的重复规则会被丢弃并记录日志。不要在后台手动编辑生成的 `data/config.yaml`，订阅或模块更新会覆盖它。

### 模块字段

| 字段 | 说明 |
| --- | --- |
| `key` | 模块唯一标识，同时是文件名（小写字母、数字、`-`、`_`，2–32 位） |
| `title` | 显示名称兼策略组名，模块间不可重名 |
| `kind` | `scene` 创建策略组；`rule` 只插入规则，不创建策略组 |
| `group` | `type` 支持 `select` / `fallback` / `url-test` / `load-balance`；可配置 `target`、`auto`、`probe`、`interval`、`timeout` |
| `match` | `domains`（DOMAIN-SUFFIX）、`rules`（额外规则）、`cidrs`（IP 网段）、`exclude`（排除表） |
| `prefer_regions` | 自动挑选节点时偏好的地区 |
| `pinned` | 固定出口节点名称，留空由策略组决定 |
| `icon` / `order` / `enabled` / `builtin` | 图标、排序、启用状态和内置标记 |

上限：64 个模块、每模块 400 个域名、200 条规则、40 个排除域名。规则类型使用白名单，目标策略组由程序自动生成。

### 示例

```json
{
  "key": "google",
  "title": "Google 反重力",
  "kind": "scene",
  "enabled": true,
  "order": 200,
  "group": {
    "type": "select",
    "auto": true,
    "probe": "https://gemini.google.com/robots.txt",
    "interval": 180,
    "timeout": 3000
  },
  "prefer_regions": ["日本", "美国", "新加坡"],
  "match": {
    "domains": ["google.com", "gstatic.com", "googleusercontent.com"],
    "rules": [],
    "cidrs": [],
    "exclude": ["dl.google.com", "mtalk.google.com"]
  }
}
```

---

## AI 功能

### AI 独立通道

设置项 `ai_enabled` 开启后，AI 相关域名会进入「AI 稳定」策略组。该组独立于普通节点选择，避免自动优选或节点自愈在会话过程中频繁切换出口 IP。

### AI 账号出口锁定

程序可为 AI 账号建立独立档案：

- 遍历节点测速并按出口 IP 聚类，生成出口画像与 IP 池；
- 锁定档案到特定出口 IP，允许在同一 IP 池内切换节点，出池时拒绝切换；
- 支持同 IP 池热切换、纯度下限、漂移告警、时区 / 语言 / 中转域名一致性检查；
- 每个档案使用独立的本地 mixed 端口，端口起始值由 `ai_port_base` 控制（默认 `17891`）；
- 若同一平台存在多个启用档案，程序不会为多个档案重复插入冲突规则。

### AI 编程工具代理环境变量

Claude Code、Codex、Gemini CLI 等命令行工具通常只读取 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量，而不读取 Windows 系统代理。AI 页面的「AI 编程工具走代理」提供：

- 检测已安装工具并保存原始用户环境变量；
- 一键将 `HTTP_PROXY` / `HTTPS_PROXY` / `https_proxy` / `http_proxy` 指向本机 mixed 端口，同时补充 `NO_PROXY`；
- 退出程序、断开连接或通过 CLI 停止内核时自动还原；
- 仅清理指向本机 VPNTray mixed 端口的变量，不修改用户自己的其他本地代理；
- 备份损坏或旧版本遗留的死端口值时，退出清理仍会移除危险值，避免 Node / Python / git / Codex 连接已关闭端口。

### AI 接口

控制台「设置 → AI 接口」提供本地 AI 调用能力：

| 接口 | 说明 |
| --- | --- |
| `GET /ai/v1/manifest` | 返回版本、权限级别、工具清单和参数说明 |
| `POST /ai/v1/call` | 调用工具，请求体 `{"tool": "...", "args": {...}}` |

鉴权 token 位于 `data/settings.json` 的 `ai_api_token`，支持 `X-AI-Token`、`Authorization: Bearer` 或 `?token=`。权限级别为 `read` / `write` / `full`，越权调用会被拒绝。当前提供 49 个工具，覆盖状态查询、节点切换、模块管理、系统修复、诊断及 AI 档案。

---

## 诊断与修复

程序内置 `yuans_nd`（Yuan Network Doctor）诊断内核，默认只读采集，不会自动修改系统。

- 采集来源：内核 API、DNS、系统网络配置、事件记录、hosts、代理状态等；
- 输出证据报告：结论、置信度、覆盖范围、证据事件和可执行动作；
- 修复动作支持前置确认、执行结果记录和撤销；
- 支持导出诊断包，便于在其他机器复盘。

日志位置：`data/logs/app.log`（应用日志）与 `data/logs/kernel.log`（mihomo 日志）。设置页「反馈」可以导出脱敏反馈包。

---

## 命令行与本地 API

### 本地端口

| 端口 | 用途 | 监听地址 |
| --- | --- | --- |
| `7891` | mihomo mixed 代理端口（HTTP / SOCKS） | `127.0.0.1` |
| `9091` | mihomo 外部控制 API | `127.0.0.1` |
| `7892` | VPNTray Web 控制台与本地 API | `127.0.0.1` |
| `8791` | OCR 桥（可选） | `127.0.0.1` |
| `53` | 本机 DNS 兜底（可选） | `127.0.0.1` |

mihomo 控制 API 的密钥位于 `data/config.yaml` 的 `external-controller` / `secret` 配置中。

### 命令行

```powershell
python -m vpntray.cli up [--no-proxy]    # 前台启动内核（调试）
python -m vpntray.cli status            # 查看当前状态
python -m vpntray.cli nodes             # 列出节点及延迟
python -m vpntray.cli set <节点名>       # 切换节点
python -m vpntray.cli best              # 测速并切换到最快节点
python -m vpntray.cli mode <rule|global|direct>
python -m vpntray.cli sub               # 强制更新订阅
python -m vpntray.cli proxy <on|off>    # 系统代理开关
python -m vpntray.cli down [--yes]      # 停止内核、还原系统代理并清理代理环境变量
```

### 常用本地 API

| 接口 | 用途 |
| --- | --- |
| `GET /api/state` | 获取应用状态快照（外层为 `{ok, state}`） |
| `POST /api/select` | 切换节点 |
| `POST /api/power` | 断开 / 连接内核 |
| `POST /api/mode` | 切换运行模式 |
| `POST /api/sysproxy` | 开关系统代理 |
| `POST /api/direct/add` / `remove` | 管理直连白名单 |
| `POST /api/module/save` / `delete` | 保存 / 删除模块 |
| `POST /api/doctor/diagnose` | 执行诊断 |
| `POST /api/aienv/apply` / `clear` | 设置 / 还原 AI 编程工具代理环境变量 |

---

## 配置与数据目录

```text
VPNTray/
├── VPNTray.exe                 主程序（onedir 发布包）
├── _internal/                  Python 运行时与打包资源
├── bin/
│   ├── mihomo.exe              内核
│   ├── GeoIP.dat
│   ├── GeoSite.dat
│   ├── country.mmdb
│   └── wintun.dll
├── data/
│   ├── config.yaml             由订阅和模块生成的 mihomo 配置（不要手动编辑）
│   ├── settings.json           应用设置
│   ├── sub_cache.yaml          订阅缓存
│   ├── modules/                分流模块 JSON
│   ├── delays.json             上次测速结果
│   ├── purity.json             节点纯净度缓存
│   ├── logs/                   app.log / kernel.log
│   └── ui/                     内核控制面板静态资源
├── README.md
└── 首次使用.txt
```

程序接管系统代理前的原始设置保存在 `%LOCALAPPDATA%\VPNTray\sysproxy_backup.json`；AI 编程工具环境变量备份保存在 `data/aienv-backup.json`。

### 重要设置项

| 键 | 默认值 | 说明 |
| --- | --- | --- |
| `mixed_port` | `7891` | 本地 mixed 代理端口 |
| `controller_port` | `9091` | mihomo 控制 API 端口 |
| `mode` | `rule` | 运行模式：`rule` / `global` / `direct` |
| `system_proxy` | `true` | 启动时接管系统代理 |
| `tun` | `false` | TUN 模式（需要管理员权限） |
| `dns_guard` | `true` | 启用本机 DNS 兜底 `127.0.0.1:53` |
| `heal` | `true` | 节点异常自动切换 |
| `auto_best` | `false` | 定时切换最快节点 |
| `ai_enabled` | `true` | 启用 AI 独立通道 |
| `ai_node` | 空 | AI 稳定组固定节点 |
| `ai_sticky` | `true` | 出口 IP 锁定与漂移检测 |
| `ai_port_base` | `17891` | AI 档案独立代理端口起始值 |
| `ocr_bridge` | `true` | 启用 OCR 桥守护 |
| `campus_enabled` | `false` | 校园网自动登录 |
| `git_proxy_sync` | `true` | 启动时对齐 git 全局代理 |
| `auto_update` | `true` | 自动检查更新 |
| `update_repo` | `ayuanjc/VPNTray` | 更新检查仓库 |

---

## 开发与构建

### 环境准备

```powershell
python -m pip install pystray pillow pyyaml requests pywin32
python run.pyw                      # 从源码启动
```

### 测试

```powershell
python -m pytest -q
```

当前测试结果：`525 passed, 1 skipped`。

### 打包与部署

```powershell
pwsh -File release.ps1              # 生成 release/VPNTray-<版本>-win64.zip，需要 PowerShell 7
python -X utf8 build/deploy.py 1.5.2
python -X utf8 build/smoke_live.py
```

- 版本号以 `vpntray/webui.py` 的 `UI_VER` 为唯一来源；`vpntray/__init__.py` 的 `__version__` 和 `assets/index.html` 的 `UI_VER` 必须同步。
- `release.ps1` 使用 PyInstaller onedir 打包，生成的文件不包含用户订阅和设置。
- `build/deploy.py` 部署到运行目录会自动备份旧 exe；部署前请确保没有残留的 `VPNTray.exe` / `mihomo.exe` 占用文件。

### 源码结构

| 路径 | 说明 |
| --- | --- |
| `vpntray/app.py` | 应用生命周期、线程、订阅、自愈、退出与断开流程 |
| `vpntray/webui.py` | 本地 HTTP 控制台与全部 `/api/*` 路由 |
| `vpntray/configgen.py` | 根据订阅和模块生成 `config.yaml` |
| `vpntray/modules.py` | 分流模块注册表与直连白名单 |
| `vpntray/kernel.py` | mihomo 进程管理与控制 API |
| `vpntray/sysproxy.py` | WinINET 系统代理备份与还原 |
| `vpntray/aienv.py` | AI 编程工具环境变量管理与退出清理 |
| `vpntray/aiaccounts.py` / `ai_exitmap.py` / `aiprobe.py` / `aiconsist.py` / `aisticky.py` | AI 出口锁定与巡检 |
| `vpntray/doctor.py` / `netdoctor.py` | 诊断内核桥接与断网急救 |
| `vpntray/dnsguard.py` / `ocrbridge.py` / `campus.py` | 本机 DNS、OCR 桥、校园网守护 |
| `vpntray/updater.py` | 自动更新与外部更新脚本 |
| `assets/index.html` | 单文件 Web 控制台 |
| `tests/` | pytest 测试集 |
| `docs/` | 设计、规范和交接文档 |
| `tools/` | 辅助脚本与自检工具 |

---

## 常见问题

### 退出 VPNTray 后无法上网

1.5.2 起，退出程序、界面「断开连接」和 `cli down` 都会自动还原用户环境变量中的代理设置。如果仍无法上网，请检查：

- 用户环境变量 `HTTP_PROXY` / `HTTPS_PROXY` / `NO_PROXY` 是否仍指向 `127.0.0.1:7891`，删除即可；
- Windows 系统 DNS 是否被设置为 `127.0.0.1`（本机 DNS 兜底停止后会导致解析失败），改回自动获取或公共 DNS；
- 系统代理是否仍开启（系统设置 → 网络和 Internet → 代理），必要时关闭；
- 若以任务管理器强制结束进程，退出钩子不会执行，手动关闭系统代理并清理上述环境变量。

### 浏览器打不开网页，但托盘显示已连接

依次检查：运行模式是否为规则模式、系统代理是否指向 `127.0.0.1:7891`、安全软件是否拦截注册表写入、当前节点是否可用。也可以在「修复」页执行一键体检。

### 安全软件拦截系统代理

若日志出现 `重新接管系统代理失败: [WinError 5]`，请将 `VPNTray.exe` 加入安全软件白名单，并允许写入 `HKCU\Software\Microsoft\Windows\CurrentVersion\Internet Settings`。

### AI 工具或 Codex 登录报地区不支持

确认运行模式为规则模式，AI 稳定组和主组使用目标地区可用的节点；如浏览器正常但 Codex 仍返回 403，可能是 Codex 的请求未经过系统代理，请在确认出口后启用 TUN 模式，或通过 AI 页临时设置代理环境变量。

### Windows SmartScreen 提示

发布包未签名，首次运行可能触发 SmartScreen。可以在解压前右键 zip 文件 → 属性 → 勾选「解除锁定」，或运行包内 `解除锁定.cmd`。请使用 GitHub Release 页面提供的 `SHA256SUMS.txt` 校验文件完整性。

### 与其他代理软件冲突

多个代理软件会竞争系统代理注册表、PAC 和 TUN 网卡。请在「修复」页检查代理冲突，关闭不需要的软件，或使用不同端口。

---

## 安全、隐私与合规

- 本程序仅监听 `127.0.0.1`，不对外提供代理服务。
- 订阅、设置、日志和缓存数据均保存在本地；不收集使用统计或遥测。
- 校园网密码使用 Windows 数据保护 API（DPAPI）保护；AI 接口 token 在状态接口中默认打码。
- 使用第三方订阅或节点时，请确保来源合法并符合服务商条款；使用本软件造成的网络访问行为由使用者自行负责。

---

## 版本摘要

| 版本 | 主要变化 |
| --- | --- |
| **1.5.2** | 退出 / 断开 / CLI 停止时自动还原代理环境变量，修复「一退出 VPNTray 就连不上网」 |
| 1.5.1 | 修复 OCR 桥自动拉起逻辑 |
| 1.5.0 | 控制台界面重做：连接状态卡、实时速率曲线、需要你处理 |
| 1.4.3 | 问题入口汇总到概览，网站诊断给出下一步，直连白名单支持 URL / 批量输入 |
| 1.4.2 | 日志降噪：DNS 兜底、OCR 桥、AI 通道退避与节流 |
| 1.4.1 | 移除旧交易通道监控模块 |
| 1.4.0 | AI 出口锁定与六页控制台布局 |
| 1.3.1 | 直连白名单模块 |
| 1.3.0 | 规则仲裁、游戏模块合并、AI 独立页面 |

完整历史请查看 [GitHub Releases](https://github.com/ayuanjc/VPNTray/releases)。