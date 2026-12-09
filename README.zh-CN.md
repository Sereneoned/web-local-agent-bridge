# Web-to-Local Agent Bridge（让网页端 AI 拥有本地全能 Agent 超能力）

简体中文 | [English](./README.md)

![Web-to-Local Agent Bridge 封面](./docs/cover.jpg)

**告别 Agent 客户端额度焦虑与昂贵 API Key 账单**：一个极简、**零第三方框架依赖的 Chrome MV3 扩展 + 本机 Python 安全桥接服务**，直接把你的**网页端无限对话 AI** 升级为拥有 **16 项本机执行工具**、**1–2 轮批量自动闭环**、**系统级安全护栏**与 **60 步一键撤销**的本地全能桌面 Agent。

![Web-to-Local Agent Bridge 架构图](./docs/architecture.jpg)

---

## 为什么做这个项目？直击 4 个真实痛点

1. **痛点 1：Agent 客户端额度见底太快，关键时刻被限流冷却**  
   专门的 AI 编程 / Agent 客户端用起来确实爽，但只要连续改几天代码、批量整理文档或反复调试报错，月度/周度 Agent 额度很快刷空，不是被迫降级弱模型就是卡在冷却时间里干瞪眼。
2. **痛点 2：自己接 API Key 按 Token 计费太烧钱**  
   脱离客户端自己挂 API Key 跑本地 Agent，每次多轮循环都要把几万 Token 的文件上下文和终端报错反复来回传；一个高强度调试的晚上就能轻松烧掉几十上百块，每次发指令都提心吊胆。
3. **痛点 3：网页端包月「无限对话」明明很香，却只能动嘴不能动手**  
   很多网页端会员明明支持旗舰模型无限/超高频对话、零额外 Token 费，却被关在浏览器沙盒里：想让它帮你改 5 个源码文件、读一份 60 页 PDF/Excel、跑段 Python 画分析图？只能一趟趟手动复制粘贴、切终端跑完再把报错贴回去，活生生沦为 AI 的「人肉搬运工」。
4. **痛点 4：粗暴接本机既怕删盘不安全，单步一问一答又像挤牙膏**  
   随便把本机端口暴露给浏览器容易遭到外部网页跨站（CSRF / DNS Rebinding）偷调，也怕模型误删系统目录；反过来如果每次只能读 200 行、每步都要手动点确认，改个小功能来回折腾十几轮，比自己动手还累。

---

## 核心工程亮点

- **零额外 API 费用**：直接复用浏览器里现有的网页端对话会话，彻底告别按 Token 烧钱。
- **抗转义 XML 批量协议（`agent-tool`）**：抛弃写多行代码极易崩溃的 JSON 转义，采用极简 ```` ```agent-tool ```` + `<tool name="...">` 标签协议，优先提取 `old`/`new`/`content`/`code`/`command` 多行主体并兼容常见工具与字段别名；内置防思考链误触与 `WLA_PROMPT_EXAMPLE` 示例防护。
- **1–2 轮搞定批量 ReAct 自动循环**：单次回复允许按顺序放入多个 `<tool>` 标签，由本机 `POST /batch` 串行执行完并自动将 `[LOCAL_AGENT_RESULT]` 填回网页对话框——**摸底轮一次拿齐所有目录/文件，执行轮一次完成改代码+跑测试，1–2 轮直接收工**！
- **内置 16 个本机全能工具**（纯 Python 标准库 HTTP 桥接，监听 `127.0.0.1:18765`）：

| 类别 | 内置工具 | 能力说明 |
| :--- | :--- | :--- |
| **文件与代码 (8)** | `list_dir` / `read_file` / `write_file` / `edit_file` / `delete_file` / `move_or_copy` / `search_files` / `grep_text` | 单次整文件直读（上限 5,000 行 / 120 KB）、精准 Diff 改代码（自动保持 CRLF/LF）、通配符与正则全盘检索、批量移动/复制 |
| **办公文档直读 (1)** | `read_document` | 原生解析 **PDF / Word (.docx) / Excel (.xlsx) / PPT (.pptx) / ZIP / HTML**（上限 100 页 / 1,000 行） |
| **脚本与终端 (2)** | `run_python` / `run_command` | 免转义直接运行多行 Python（数据分析/画图/处理文档）与 PowerShell 命令（最长 600s 超时） |
| **联网与下载 (1)** | `web_fetch` | 抓取网页正文/API（自动清洗 HTML）或直接下载文件到本地磁盘 |
| **桌面与系统 (4)** | `clipboard` / `open_path` / `system_info` / `screenshot` | 读写系统剪贴板、用默认程序打开文件/在资源管理器定位、查看硬件/磁盘/窗口/进程、全屏截图 |

- **全能模式下依然硬核的安全底线**：
  1. **三重本机校验**：仅绑定 `127.0.0.1`，强校验 `Host`（防 DNS Rebinding）、`Origin` 白名单（防任意外部网站跨站访问）与常量时间比对的 256 位随机 `X-Local-Agent-Token`。
  2. **单目录沙箱 / 全盘 + 系统级护栏双模式**：传 `-SandboxOnly` 严格锁定单个工作目录（防符号链接逃逸）；全盘模式下依然硬编码拦截对 `C:\Windows`、`Program Files`、盘符根目录等关键系统路径的写删，以及 `format`、`diskpart`、`rd /s /q C:\`、`rm -rf /` 等毁灭性命令。
  3. **60 步自动 Undo 撤销栈 + 随时一键急停**：所有文件写/改/删均自动留存备份，面板一键回退；网页右上角悬浮条常驻红色 **「⏹ 暂停自动」**，并支持随时切换 **🛡 安全确认模式**（每步人工点头再执行）。
  4. **无黑窗后台常驻**：支持 `start_bridge_bg.ps1` 通过 `pythonw.exe` 无黑窗静默常驻，日志自动写入 `~/.web_local_agent/bridge.log` 且绝不打印明文 Token。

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

2. **加载 Chrome 扩展**：浏览器打开 `chrome://extensions/` → 开启右上角「开发者模式」→「加载已解压的扩展程序」→ 选择本仓库的 `extension` 目录。  
   *(如需支持自定义/私有部署的网页端 AI 域名，只需在 `extension/manifest.json` 的 `content_scripts[0].matches` 与 `bridge/server.py` 白名单中各加一行即可。)*
3. **开始对话**：打开任意主流网页端 AI 对话页面 → 点击右上角悬浮胶囊确认绿灯已连接 → 一键复制/载入 [`prompts/system_prompt.md`](./prompts/system_prompt.md) 到系统提示词或开场消息，即可直接让网页 AI 帮你读代码、改工程、解 PDF/Excel 与跑脚本！

> 随时停止后台服务：`powershell -ExecutionPolicy Bypass -File .\stop_bridge.ps1`

---

## 运行单元测试与安全校验

```powershell
python -m unittest discover -s tests -v
```

覆盖 Node.js 解析器实测、Chrome MV3 清单校验、Host/Origin/Token 安全拦截、沙箱路径逃逸拦截、全盘模式系统护栏、端到端 `/batch` 批量执行与多步 Undo 恢复。

## 开源协议

MIT — 详见 [LICENSE](./LICENSE)。
