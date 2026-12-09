# Web-to-Local Agent Bridge (`web-local-agent-bridge`)

[简体中文](./README.zh-CN.md) | English

![Turn Your Web AI Into a Local Agent](./docs/cover-en.jpg)

**Upgrade any unlimited Web AI Chat into a Codex-class, security-hardened Local Desktop Agent — with zero extra API token bills.**

Now at **`v3.1.0`**: a lightweight, **zero-heavy-framework Chrome MV3 Extension + Localhost Python Bridge** featuring **27 built-in local tools**, a **Universal Stdio MCP Client Hub**, **multi-file `apply_patch` with 50ms Auto-Lint**, **Repo Map (`code_outline`)**, a **warm persistent PowerShell session**, a **background task manager with live streaming & process-tree kill**, **Windows 11 native WinRT OCR**, and **disk-persisted 30-batch Checkpoints**.

![Web-to-Local Agent Bridge Architecture](./docs/architecture.jpg)

---

## Why Build This? 4 Real-World Pain Points Solved

1. **Agent Client Quotas Run Dry Way Too Fast**  
   Dedicated coding Agents (IDE/CLI Agents) are great, but heavy multi-file refactoring, batch document processing, or long debugging sessions burn through monthly/weekly Agent quotas in days — forcing you into cooldowns or downgraded models right in the middle of real work.
2. **Pay-As-You-Go API Keys Burn Cash Like Water**  
   Running a local Agent over raw API keys sends tens of thousands of context tokens back and forth on every multi-step loop (reading files → editing → running tests → retrying errors). A single intense evening can easily burn dozens of dollars in API bills.
3. **Unlimited Web Subscriptions Are Trapped Behind Glass**  
   Many web-based AI subscriptions offer **unlimited or ultra-generous daily chat** with frontier models at a flat monthly fee — yet they can only output text inside a browser tab. You end up copy-pasting code, PDFs, and terminal errors back and forth like a human courier.
4. **Naive Browser-to-Local Hacks Are Either Dangerous or Painfully Slow**  
   Exposing localhost casually invites CSRF / DNS-rebinding attacks or accidental destructive commands; conversely, reading 200 lines per turn with fragile JSON escaping turns a 2-minute task into a 15-turn slog.

---

## What's New in `v3.1.0` (27 Tools + Universal MCP Bus)

| Subsystem | Module | Key Capabilities |
| :--- | :--- | :--- |
| **Code Intelligence & Multi-File Patch** | `bridge/code_intel.py` | `apply_patch` (Codex-style `*** Begin Patch` / unified diff with fuzzy matching), **50ms Auto-Lint** after every write/edit/patch (Python AST / Node `--check` / JSON / PowerShell), `code_outline` (Repo Map with exact line numbers), `project_context` (`AGENTS.md` / `README` + `git status`) |
| **Warm Persistent Shell & Background Tasks** | `bridge/session_shell.py`, `bridge/tasks.py` | Persistent warm PowerShell worker (zero 0.8s cold-start, preserves `cd` & env vars across turns), `start_task` / `list_tasks` / `task_logs` / `task_input` / `task_kill`, real-time `/live` output streaming, `/cancel` process-tree kill, ANSI stripping & huge-log spillover |
| **Persistent Checkpoints & Bookmarks** | `bridge/storage.py` | Disk-persisted last **30 batch Checkpoints** (one-click full-turn rollback surviving restarts), **5 recent workspace bookmarks**, automatic 7-day cache cleanup |
| **Windows 11 Native OCR** | `bridge/ocr_win.py` | `ocr_image` using native WinRT `Windows.Media.Ocr` (zero third-party OCR dependencies; auto-captures screen & OCRs when no path is given) |
| **Universal Stdio MCP Hub** | `bridge/mcp_hub.py`, `bridge/mcp_servers.example.json` | `mcp_list` / `mcp_call` lazy-loading ANY local JSON-RPC 2.0 stdio MCP server (`chrome-devtools`, Windows desktop UI automation, databases, GitHub, etc.) |
| **Parallel Batch Engine v3.1** | `bridge/tools.py`, `bridge/server.py` | Automatic multi-threaded parallel execution for consecutive read-only calls inside `POST /batch`, **45 KB total feedback budget** preventing browser lag, fuzzy `edit_file` matching, fast `git grep` path, silent heartbeat + 2 MB rotating logs |
| **Chrome MV3 Extension v3.1** | `extension/` | Live scrolling execution logs + instant process-tree kill button, 1-click recent workspace chips, 1-click **"📋 Inject Project Context"**, truncated tool-block detection + auto-continue button, hotkeys (`Alt+Shift+P/K/V`), 5-layer anti-replay gates |

---

## 27 Built-In Full-Power Local Tools

| Category | Tools | Capabilities |
| :--- | :--- | :--- |
| **Code Intel, Files & Patch (12)** | `project_context`, `code_outline`, `list_dir`, `read_file`, `read_document`, `apply_patch`, `edit_file`, `write_file`, `delete_file`, `move_or_copy`, `search_files`, `grep_text` | Repo Map & Git context, 5,000-line / 120 KB full-file reads, native **PDF / DOCX / XLSX / PPTX / ZIP / HTML / OCR** extraction, multi-file `apply_patch` + 50ms Auto-Lint, fuzzy `edit_file`, fast `git grep` |
| **Warm Shell & Background Tasks (7)** | `run_python`, `run_command`, `start_task`, `list_tasks`, `task_logs`, `task_input`, `task_kill` | Raw multi-line Python (up to 600s), warm persistent PowerShell session, non-blocking dev-server / long-job background task manager with stdin feed & process-tree kill |
| **Web, Native OCR & Desktop (6)** | `web_fetch`, `ocr_image`, `screenshot`, `clipboard`, `open_path`, `system_info` | Clean web/API fetching & file downloads, Win11 native Chinese/English OCR (image or live screen), screenshots, clipboard, Explorer reveal, system/window/process inspection |
| **Universal MCP Bus (2)** | `mcp_list`, `mcp_call` | Lazily discover and call ANY local stdio MCP server configured in `bridge/mcp_servers.json` |

---

## Hardened Local Security (Always Enforced)

1. **Loopback + 3-Layer Auth**: Binds strictly to `127.0.0.1`, enforces `Host` allowlist (blocks DNS rebinding), `Origin` allowlist (`chrome-extension://` + mainstream web AI origins + optional `WLA_ALLOWED_ORIGINS` env var, blocking arbitrary site CSRF), and constant-time (`hmac.compare_digest`) 256-bit random `X-Local-Agent-Token`.
2. **Workspace Sandbox OR Full-Access + OS Seatbelt**: Launch with `-SandboxOnly` for strict symlink-safe single-directory confinement, or full-access mode with hardcoded write/delete blocks on OS-critical paths (`C:\Windows`, `Program Files`, `/etc`, `/usr`, drive roots) and catastrophic commands (`format`, `diskpart`, `bcdedit`, `rd /s /q C:\`, `rm -rf /`).
3. **Disk-Persisted 30-Batch Checkpoints + 60-Step Undo + Emergency Stop**: Every mutation automatically snapshots original bytes for instant rollback even across restarts; hit **`⏹ 暂停自动`** (`Alt+Shift+P`), kill running process trees (`Alt+Shift+K`), or toggle **🛡 Safe Confirmation Mode** anytime.
4. **Detached Background Mode (`pythonw.exe`)**: `start_bridge_bg.ps1` runs silently without a console window with 2 MB rotating logs in `~/.web_local_agent/bridge.log` (never prints plaintext tokens).

---

## Quick Start (Windows)

```powershell
git clone https://github.com/Sereneoned/web-local-agent-bridge.git
cd web-local-agent-bridge

# 1. Start the local bridge (auto-generates a random auth token & syncs extension/local_defaults.js)
.\start_bridge.bat
# Or run silently in the background (no console window):
powershell -ExecutionPolicy Bypass -File .\start_bridge_bg.ps1 -Workspace "D:\Projects"
# Or restrict strictly to a single sandboxed folder:
powershell -ExecutionPolicy Bypass -File .\start_bridge.ps1 -Workspace "D:\Projects" -SandboxOnly
```

*(Gitee mirror: `git clone https://gitee.com/Sereneoned/web-local-agent-bridge.git`)*

2. **Optional — Connect Local MCP Servers**: Copy `bridge/mcp_servers.example.json` to `bridge/mcp_servers.json` and point it to any stdio MCP server you want exposed to your web AI (`chrome-devtools`, desktop UI automation, databases, etc.).
3. **Load the Chrome Extension**: Open `chrome://extensions/` → enable **Developer Mode** → **Load unpacked** → select `extension/`.  
   *(Need a custom web AI domain? Add its URL pattern to `content_scripts[0].matches` in `extension/manifest.json` and pass `WLA_ALLOWED_ORIGINS="https://your-chat.example"` before starting the bridge.)*
4. **Start Chatting**: Open your preferred web AI chat, confirm the green online capsule in the top-right corner, copy/inject [`prompts/system_prompt.md`](./prompts/system_prompt.md), and enjoy Codex-class local execution with **$0 extra API cost**!

> Stop background bridge anytime: `powershell -ExecutionPolicy Bypass -File .\stop_bridge.ps1`

---

## Run Unit & Security Tests

```powershell
python -m unittest discover -s tests -v
```

Covers the Node.js v3.1 XML/JSON parser runtime (including truncation detection & 45 KB feedback budget), Chrome MV3 manifest verification, Host/Origin/Token security enforcement, sandbox path-escape blocking, full-access OS seatbelts, parallel read-only `/batch`, warm persistent PowerShell session, `apply_patch` + Auto-Lint, Repo Map, background tasks, Win11 native OCR, disk-persisted Checkpoints, and portable end-to-end JSON-RPC 2.0 Stdio MCP Hub testing.

## License

MIT — see [LICENSE](./LICENSE).
