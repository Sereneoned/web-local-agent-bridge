# Web-to-Local Agent Bridge v3.1（让网页端 AI 拥有 Codex 级全能本地 Agent 超能力）

简体中文 | [English](./README.md)

![Web-to-Local Agent Bridge 封面](./docs/cover.jpg)

**告别 Agent 客户端额度焦虑与昂贵 API Key 账单**：一个极简、**零重型框架依赖的 Chrome MV3 扩展 + 本机 Python 安全桥接运行时**，直接把你的**网页端无限对话 AI** 升级为拥有 **27 项本机执行工具**、**通用 Stdio MCP 总线**、**多文件 `apply_patch` + 50ms 自动语法校验**、**暖机持久 Shell + 后台任务管理**、**Win11 原生 OCR**、**硬盘持久化 30 批整轮回滚**与 **系统级安全护栏** 的 Codex 级本地全能桌面 Agent。

![Web-to-Local Agent Bridge 架构图](./docs/architecture.jpg)

---

## 为什么做这个项目？直击 4 个真实痛点

1. **痛点 1：Agent 客户端额度见底太快，关键时刻被限流冷却**  
   专门的 AI 编程 / Agent 客户端用起来确实爽，但只要连续改几天代码、批量整理文档或反复调试报错，月度/周度 Agent 额度很快刷空，不是被迫降级弱模型就是卡在冷却时间里干瞪眼。
2. **痛点 2：自己接 API Key 按 Token 计费太烧钱**  
   脱离客户端自己挂 API Key 跑本地 Agent，每次多轮循环都要把几万 Token 的文件上下文和终端报错反复来回传；一个高强度调试的晚上就能轻松烧掉几十上百块。
3. **痛点 3：网页端包月「无限对话」明明很香，却只能动嘴不能动手**  
   很多网页端会员明明支持旗舰模型无限/超高频对话、零额外 Token 费，却被关在浏览器沙盒里，让人活生生沦为反复复制粘贴的「人肉搬运工」。
4. **痛点 4：粗暴接本机既怕删盘不安全，单步一问一答又像挤牙膏**  
   随便暴露本机端口易遭跨站 CSRF / DNS Rebinding 攻击或模型误删系统盘；反过来如果每次只能读 200 行、写完还要再跑一轮检查语法、每步单挑执行，效率低到抓狂。

---

## `v3.1.0` 全新升级架构（27 项工具 + 通用 MCP 总线）

| 核心模块 | 文件 | 关键能力 |
| :--- | :--- | :--- |
| **代码智能 & 多文件补丁** | `bridge/code_intel.py` | `apply_patch`（Codex 风格多文件补丁 + 模糊容错）、写/改/补丁后 **50ms 自动语法校验**（Python AST / Node `--check` / JSON / PS1，附带 `[Auto-Lint: OK]`）、`code_outline`（Repo Map 秒出全部类/函数行号）、`project_context`（`AGENTS.md` + `git status`） |
| **暖机持久 Shell & 后台任务** | `bridge/session_shell.py`, `bridge/tasks.py` | 常驻暖机 PowerShell 会话（消除 0.8s 冷启、跨轮保留 `cd` 与环境变量）、`start_task` / `list_tasks` / `task_logs` / `task_input` / `task_kill`、实时输出流（`/live`）、进程树强杀（`/cancel`）、ANSI 去噪与超长日志自动落盘 |
| **硬盘持久化快照 & 书签** | `bridge/storage.py` | 硬盘持久化最近 **30 批 Checkpoint**（跨重启照样一键整轮回滚）、最近 **5 个工作目录快捷书签**、自动清理 7 天前过期缓存 |
| **Windows 11 原生 OCR** | `bridge/ocr_win.py` | `ocr_image` 基于 WinRT `Windows.Media.Ocr` 零依赖识别中英文图片文字（**不传路径时自动截屏并即时 OCR**） |
| **通用 Stdio MCP 总线** | `bridge/mcp_hub.py`, `bridge/mcp_servers.example.json` | `mcp_list` / `mcp_call` 懒加载任意本地 JSON-RPC 2.0 stdio MCP 服务（可接 Chrome 浏览器控制、Windows 桌面自动化、数据库、GitHub 等） |
| **并发批量引擎 v3.1** | `bridge/tools.py`, `bridge/server.py` | `POST /batch` 连续只读工具自动多线程并发、**45 KB 总回传预算**防卡死网页、`edit_file` 模糊容错、`git grep` 极速路径、静默心跳 + 2 MB 滚动日志 |
| **Chrome MV3 扩展 v3.1** | `extension/` | 实时滚动执行日志 + 一键进程树强杀、常用目录 1 秒切换芯片、一键「📋 注入项目概况」、截断工具块识别与续写按钮、全局快捷键（`Alt+Shift+P/K/V`）、5 重防重放门禁 |

---

## 27 个内置全能本地工具

| 类别 | 内置工具 | 能力说明 |
| :--- | :--- | :--- |
| **代码智能、全盘文件与补丁 (12)** | `project_context`, `code_outline`, `list_dir`, `read_file`, `read_document`, `apply_patch`, `edit_file`, `write_file`, `delete_file`, `move_or_copy`, `search_files`, `grep_text` | Repo Map 与 Git 概况、单次整文件直读（5,000 行 / 120 KB）、原生直读 **PDF / DOCX / XLSX / PPTX / ZIP / HTML / OCR**、多文件 `apply_patch` + 50ms Auto-Lint、模糊容错 `edit_file`、`git grep` 极速检索 |
| **暖机终端与后台任务管理 (7)** | `run_python`, `run_command`, `start_task`, `list_tasks`, `task_logs`, `task_input`, `task_kill` | 免转义多行 Python（最长 600s）、暖机常驻 PowerShell 会话、非阻塞后台进程管理（开发服务器/长脚本实时看日志、喂交互输入、强杀进程树） |
| **联网、原生 OCR 与桌面 (6)** | `web_fetch`, `ocr_image`, `screenshot`, `clipboard`, `open_path`, `system_info` | 抓取网页正文/API 或下载落盘、Win11 原生中英文 OCR（读图或直接截屏识字）、全屏截图、剪贴板、资源管理器定位、系统/窗口/进程查询 |
| **通用 MCP 总线 (2)** | `mcp_list`, `mcp_call` | 懒加载发现与调用 `bridge/mcp_servers.json` 中配置的任意本地 MCP 工具 |

---

## 全能模式下依然硬核的安全底线

1. **三重本机校验**：仅绑定 `127.0.0.1`，强校验 `Host`（防 DNS Rebinding）、`Origin` 白名单（放行扩展 + 主流网页端 AI 域名 + 可配环境变量 `WLA_ALLOWED_ORIGINS`，阻断任意外部网站跨站 CSRF）与常量时间比对的 256 位随机 `X-Local-Agent-Token`。
2. **单目录沙箱 / 全盘 + 系统级护栏双模式**：传 `-SandboxOnly` 严格锁定单个工作目录（防符号链接逃逸）；全盘模式下依然硬编码拦截对 `C:\Windows`、`Program Files`、`/etc`、盘符根目录的写删以及 `format`、`diskpart`、`rd /s /q C:\`、`rm -rf /` 等毁灭性命令。
3. **持久化 30 批整轮回滚 + 60 步撤销栈 + 随时急停强杀**：写/改/删前自动留档快照，重启后仍可一键回滚整轮改动；悬浮胶囊常驻红色 **「⏹ 暂停自动」**（`Alt+Shift+P`）与进程树强杀（`Alt+Shift+K`），随时可切 **🛡 安全确认模式**。
4. **无黑窗后台常驻**：`start_bridge_bg.ps1` 基于 `pythonw.exe` 无黑窗静默常驻，2 MB 滚动日志写入 `~/.web_local_agent/bridge.log` 且绝不输出明文 Token。

---

## 3 分钟快速上手（Windows）

```powershell
git clone https://github.com/Sereneoned/web-local-agent-bridge.git
cd web-local-agent-bridge

# 1. 启动本地安全桥接（自动生成随机 Token 并同步至 extension/local_defaults.js）
.\start_bridge.bat
# 如需无黑窗后台静默常驻：
powershell -ExecutionPolicy Bypass -File .\start_bridge_bg.ps1 -Workspace "D:\Projects"
# 如需严格锁定单目录沙箱：
powershell -ExecutionPolicy Bypass -File .\start_bridge.ps1 -Workspace "D:\Projects" -SandboxOnly
```

*(Gitee 国内镜像：`git clone https://gitee.com/Sereneoned/web-local-agent-bridge.git`)*

2. **可选 — 挂载任意本地 MCP Server**：复制 `bridge/mcp_servers.example.json` 为 `bridge/mcp_servers.json`，按需填入本地 MCP 启动命令（如 Chrome DevTools、桌面自动化、数据库等），保存后模型调用 `mcp_list` 即可热发现。
3. **加载 Chrome 扩展**：浏览器打开 `chrome://extensions/` → 开启右上角「开发者模式」→「加载已解压的扩展程序」→ 选择本仓库 `extension/` 目录。  
   *(如需支持自定义/私有网页端 AI 域名，只需在 `extension/manifest.json` 增加对应匹配项，并在启动桥接前设置环境变量 `WLA_ALLOWED_ORIGINS="https://your-chat.example"`。)*
4. **开始对话**：打开常用网页端 AI 对话页 → 确认右上角绿灯在线 → 一键复制/注入 [`prompts/system_prompt.md`](./prompts/system_prompt.md) 协议提示词（或在面板点「📋 注入项目概况」），即可零额外 API 费畅享 Codex 级本地全能开发！

> 随时停止后台服务：`powershell -ExecutionPolicy Bypass -File .\stop_bridge.ps1`

---

## 运行单元测试与安全校验

```powershell
python -m unittest discover -s tests -v
```

完整覆盖 Node.js v3.1 解析器实测（含截断检测与 45 KB 预算保护）、Chrome MV3 清单校验、Host/Origin/Token 安全拦截、沙箱防逃逸、全盘系统护栏、只读并发 `/batch`、暖机持久 Shell、多文件 `apply_patch` + 50ms Auto-Lint、Repo Map、后台任务管理、Win11 原生 OCR、持久化 Checkpoint 与可移植 JSON-RPC 2.0 Stdio MCP 端到端测试。

## 开源协议

MIT — 详见 [LICENSE](./LICENSE)。
