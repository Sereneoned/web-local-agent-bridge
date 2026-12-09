# Web-to-Local Agent Bridge (`web-local-agent-bridge`)

[简体中文](./README.zh-CN.md) | English

![Turn Your Web AI Into a Local Agent](./docs/cover-en.jpg)

**Upgrade any unlimited Web AI Chat into a full-power, security-hardened Local Desktop Agent — with zero extra API token bills.**

A lightweight, **zero-external-dependency Chrome MV3 Extension + Localhost Python Bridge** that gives your browser-based AI chat **16 native local tools** (full-disk or sandboxed file & code editing, native PDF/Word/Excel/PPT/ZIP reading, multi-line Python & PowerShell execution, web fetching/downloading, clipboard/Explorer/screenshot control), **batch ReAct auto-looping**, **OS-level safety seatbelts**, and a **60-step one-click Undo stack**.

![Web-to-Local Agent Bridge Architecture](./docs/architecture.jpg)

---

## Why Build This? 4 Real-World Pain Points Solved

1. **Agent Client Quotas Run Dry Way Too Fast**  
   Dedicated coding Agents (IDE/CLI Agents) are fantastic, but heavy multi-file refactoring, batch document processing, or long debugging sessions burn through monthly/weekly Agent quotas in days — forcing you into rate-limit cooldowns or downgraded models right in the middle of real work.
2. **Pay-As-You-Go API Keys Burn Cash Like Water**  
   Running a local Agent over raw API keys sends tens of thousands of context tokens back and forth on every multi-step loop (reading files → editing → running tests → retrying errors). A single intense evening can easily burn dozens of dollars in API bills.
3. **Unlimited Web Subscriptions Are Trapped Behind Glass**  
   Many web-based AI subscriptions offer **unlimited or ultra-generous daily chat** with frontier models at a flat monthly fee — yet they can only output text inside a browser tab. Want the AI to inspect 5 source files, parse a 60-page PDF/Excel workbook, run a Python chart script, or reorganize your downloads folder? You end up copy-pasting code and terminal logs back and forth like a human courier.
4. **Naive Browser-to-Local Hacks Are Either Dangerous or Painfully Slow**  
   Exposing localhost casually invites CSRF / DNS-rebinding attacks or accidental destructive commands; conversely, reading 200 lines per turn with manual clicks turns a 2-minute task into a 15-turn slog.

---

## Architecture & Engineering Highlights

- **Zero Extra API Cost**: Reuses your existing browser AI chat session natively — **$0 per-token API charges**.
- **XML-Block Batch Protocol (`agent-tool`)**: Uses clean multi-line XML tags (`<tool name="...">`) instead of fragile JSON escaping (multi-line code, HTML, regex, and backslashes never break parsing). Multi-line body fields (`old`, `new`, `content`, `code`, `command`) are extracted first, with automatic tool/field alias tolerance.
- **1–2 Turn Batch ReAct Auto-Loop**: Multiple `<tool>` tags in a single reply run sequentially via `POST /batch` and automatically feed a structured `[LOCAL_AGENT_RESULT]` back into the chat — finishing complex read → edit → verify tasks in **1–2 turns** instead of 15. Includes anti-thinking-leak protection and `WLA_PROMPT_EXAMPLE` guards so examples never false-trigger.
- **16 Built-In Full-Power Local Tools** (pure Python stdlib HTTP server on `127.0.0.1:18765`):

| Category | Tools | Capabilities |
| :--- | :--- | :--- |
| **Files & Code (8)** | `list_dir`, `read_file`, `write_file`, `edit_file`, `delete_file`, `move_or_copy`, `search_files`, `grep_text` | Read full files in one shot (up to 5,000 lines / 120 KB), unified-diff edits preserving CRLF/LF, wildcard & regex search, batch move/copy |
| **Office & Archives (1)** | `read_document` | Native extraction for **PDF, DOCX, XLSX, PPTX, ZIP, HTML** (up to 100 pages / 1,000 rows) |
| **Scripts & Shell (2)** | `run_python`, `run_command` | Multi-line raw Python execution without shell escaping + PowerShell/terminal commands (up to 600s timeout) |
| **Web & Download (1)** | `web_fetch` | Clean HTML/API scraping or direct file downloads to local disk |
| **Desktop & System (4)** | `clipboard`, `open_path`, `system_info`, `screenshot` | Clipboard read/write, launch files / reveal in Explorer, hardware/disk/window/process inspection, desktop screenshots |

- **Hardened Local Security (Always Enforced)**:
  1. **Loopback + 3-Layer Auth**: Binds strictly to `127.0.0.1`, enforces `Host` allowlist (blocks DNS rebinding), `Origin` allowlist (`chrome-extension://` + configured web AI origins, blocks arbitrary site CSRF), and constant-time (`hmac.compare_digest`) 256-bit random `X-Local-Agent-Token`.
  2. **Workspace Sandbox OR Full-Access + OS Seatbelt**: Launch with `-SandboxOnly` for strict symlink-safe single-directory confinement, or full-access mode with hardcoded write/delete blocks on OS-critical paths (`C:\Windows`, `Program Files`, `/etc`, `/usr`, drive roots) and catastrophic commands (`format`, `diskpart`, `bcdedit`, `rd /s /q C:\`, `rm -rf /`).
  3. **60-Step One-Click Undo + Always-Visible Emergency Stop**: Every `write_file` / `edit_file` / `delete_file` snapshots the prior state automatically; hit the floating **`⏹ 暂停自动`** button or switch to **🛡 Safe Confirmation Mode** anytime.
  4. **Detached Background Mode (`pythonw.exe`)**: `start_bridge_bg.ps1` runs silently without a console window and logs to `~/.web_local_agent/bridge.log` (never prints plaintext tokens).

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

2. **Load the Chrome Extension**: Open `chrome://extensions/` → enable **Developer Mode** → **Load unpacked** → select the `extension/` folder.  
   *(Need a custom web AI chat domain? Just add its URL pattern to `content_scripts[0].matches` in `extension/manifest.json` and reload.)*
3. **Start Chatting**: Open your preferred web AI chat page, click the floating top-right capsule to copy/inject the system prompt from [`prompts/system_prompt.md`](./prompts/system_prompt.md), and ask the AI to inspect files, edit code, parse PDFs/Excel, or run Python right on your machine!

> Stop background bridge anytime: `powershell -ExecutionPolicy Bypass -File .\stop_bridge.ps1`

---

## Run Unit & Security Tests

```powershell
python -m unittest discover -s tests -v
```

Covers the Node.js XML/JSON parser runtime, Chrome MV3 manifest verification, Host/Origin/Token security enforcement, sandbox path-escape blocking, full-access OS seatbelts, E2E `/batch` execution, and multi-step Undo resurrection.

## License

MIT — see [LICENSE](./LICENSE).
