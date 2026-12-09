/**
 * Web Local Agent Bridge — Content Script for mainstream Web AI Chat pages
 *
 * Bridges mainstream Web AI Chat pages with the local
 * sandboxed Python Bridge via background.js service worker.
 */

(function () {
  if (window.__WEB_LOCAL_AGENT_LOADED__) return;
  window.__WEB_LOCAL_AGENT_LOADED__ = true;

  const Parser = window.WebAgentToolParser;
  if (!Parser) {
    console.error("[WebLocalAgent] WebAgentToolParser not loaded.");
    return;
  }

  const SYSTEM_PROMPT = `【本地代理桥接协议 · 极速拉满版 v2.1】
我知道你本身是纯文本大模型，不需要你假装直接控制硬盘或编造结果。
真实机制：我浏览器里的本地插件（Web Local Agent Bridge v2.1，连接本机 127.0.0.1 全盘全能代理）会自动监听你回复最末尾的 \`agent-tool\` 纯文本代码块，按顺序在我本机真实执行，再把真实结果以 \`[LOCAL_AGENT_RESULT]\` 自动发回给你。

## 极速少轮铁律（务必严格执行，严禁挤牙膏！）
1. **整文件一次读完**：\`read_file\` 默认直接返回整文件（上限 5,000 行 / 120 KB），**不要传 \`end_line=200\` 自己拆分页**！读 PDF/Word/Excel 也直接用 \`read_document\`（支持 100 页 / 1,000 行 / 120 KB）。
2. **1~2 轮搞定原则（大力合并批处理）**：
   - 同一次 \`agent-tool\` 代码块里可按顺序放多个 \`<tool>\` 标签（串行依次执行）！
   - **摸底轮（第 1 轮）**：把需要看的所有目录、搜索、多个文件的 \`read_file\` 合并放进**同一个**代码块一次性拿齐。
   - **执行+验证轮（第 2 轮）**：把所有 \`edit_file\` / \`write_file\` **和** 语法检查/测试命令（\`run_command\` 或 \`run_python\`）放进**同一个**代码块里顺序跑完！
   - **一步到位优先 \`run_python\`**：遇到多处批量修改、数据分析、画图、生成/修改 Office/PDF 文档或脚本任务，直接写 1 段 \`run_python\` 一次性完成“读 + 改 + 自检”，**1 轮直接收工**！
3. **禁止无意义复查轮次**：\`edit_file\` 已自带统一 diff 输出，验证命令退出码为 0 即可直接中文总结，**不要再多跑一轮 \`read_file\` 复查**。
4. **防误触规则**：严禁在思考过程（thinking/reasoning）中写出完整的 \`<tool ...>...</tool>\` 标签；只在正文最末尾的 \`agent-tool\` 代码块里输出最终调用，输出完立刻停止等待 \`[LOCAL_AGENT_RESULT]\`。普通闲聊/问答不需要工具时直接回答。

## 格式示例（实际调用去掉 example="true"；全盘已放开，直接传任意绝对路径如 \`C:\\Users\\YourName\\Desktop\\...\`）
\`\`\`agent-tool
<!-- WLA_PROMPT_EXAMPLE -->
<tool name="read_file" example="true">
<path>C:\\Users\\YourName\\Desktop\\demo.js</path>
</tool>
\`\`\`

## 16 个满配本地工具
一、文件与代码：
1. \`list_dir\`：列目录树（最多 1000 项） — \`<path>\`、\`<depth>\`（默认 3，最大 10）、\`<include_hidden>\`
2. \`read_file\`：整文件直读（默认全读，上限 5000 行/120KB） — \`<path>\`（可选 \`<start_line>\`/\`<end_line>\`）
3. \`read_document\`：直读 **PDF / DOCX / XLSX / PPTX / ZIP / HTML**（100 页/1000 行/120KB） — \`<path>\`（可选 \`<page_start>\`/\`<page_end>\`）
4. \`write_file\`：创建或完整覆写文件 — \`<path>\`、\`<content>\`（原始代码，无需转义）
5. \`edit_file\`：精确查找替换（支持同轮连改多处） — \`<path>\`、\`<old>\`、\`<new>\`、\`<replace_all>\`
6. \`delete_file\`：删除单个文件（可一键撤销） — \`<path>\`
7. \`move_or_copy\`：移动/重命名/复制文件或文件夹 — \`<src>\`、\`<dst>\`、\`<mode>\`（move/copy）、\`<overwrite>\`
8. \`search_files\`：通配符找文件（最多 400 条） — \`<pattern>\`、\`<path>\`
9. \`grep_text\`：递归搜内容（最多 400 条） — \`<query>\`、\`<path>\`、\`<regex>\`、\`<glob>\`

二、脚本执行、联网与桌面控制：
10. \`run_python\`（最高效，强烈推荐）：运行多行 Python（已装 fitz/pypdf/docx/openpyxl/pptx/PIL/requests/bs4，超时默认 120s 最大 600s） — \`<code>\`、\`<cwd>\`、\`<timeout>\`
11. \`run_command\`：执行 PowerShell（git/pip/npm/系统脚本，默认 120s 最大 600s） — \`<command>\`、\`<cwd>\`、\`<timeout>\`
12. \`web_fetch\`：抓取网页/API 或直接下载文件 — \`<url>\`、\`<method>\`、\`<headers>\`、\`<body>\`、\`<save_to>\`、\`<raw>\`
13. \`clipboard\`：读写 Windows 剪贴板 — \`<action>\`（get/set）、\`<text>\`
14. \`open_path\`：打开文件/文件夹/网址，或在资源管理器定位 — \`<target>\`、\`<reveal>\`（true/false）
15. \`system_info\`：查硬件/磁盘/窗口/进程/环境 — \`<scope>\`（summary/disks/windows/processes/env/all）
16. \`screenshot\`：全屏截图保存为 PNG — \`<save_to>\``;

  const LOCAL_DEFAULTS = window.WLA_LOCAL_DEFAULTS || {};
  const CONFIG_VERSION = 3;
  const DEFAULT_SETTINGS = {
    configVersion: CONFIG_VERSION,
    bridgeUrl: LOCAL_DEFAULTS.bridgeUrl || "http://127.0.0.1:18765",
    token: LOCAL_DEFAULTS.token || "",
    autoRunRead: LOCAL_DEFAULTS.autoRunRead !== undefined ? LOCAL_DEFAULTS.autoRunRead : true,
    autoRunWrite: LOCAL_DEFAULTS.autoRunWrite !== undefined ? LOCAL_DEFAULTS.autoRunWrite : true,
    autoRunExec: LOCAL_DEFAULTS.autoRunExec !== undefined ? LOCAL_DEFAULTS.autoRunExec : true,
    autoSubmit: LOCAL_DEFAULTS.autoSubmit !== undefined ? LOCAL_DEFAULTS.autoSubmit : true,
    maxAutoSteps: Number(LOCAL_DEFAULTS.maxAutoSteps || 50),
    customInputSelector: "",
    customSubmitSelector: "",
  };

  let settings = { ...DEFAULT_SETTINGS };
  let bridgeState = {
    online: false,
    workspace: "",
    workspaceName: "",
    allowShell: true,
    fullAccess: true,
    lockWorkspace: false,
    undoCount: 0,
    toolsCount: 16,
    lastError: "",
  };

  let panelOpen = false;
  let autoPaused = false;
  let autoStepCount = 0;
  let armedForAutoRun = false;
  let isExecutingBatch = false;
  let currentUrl = location.href;
  let logs = [];

  // Map<HTMLElement (<pre>), BlockRecord>
  const blockRecords = new WeakMap();
  const activeRecords = new Set();

  function getExecStorageKey() {
    return `wla_exec_v1:${location.pathname}`;
  }

  function loadExecutedSignatures() {
    try {
      const raw = localStorage.getItem(getExecStorageKey());
      const arr = raw ? JSON.parse(raw) : [];
      return new Set(Array.isArray(arr) ? arr : []);
    } catch (_) {
      return new Set();
    }
  }

  let executedSignatures = loadExecutedSignatures();

  function markSignatureExecuted(sig) {
    executedSignatures.add(sig);
    try {
      const arr = Array.from(executedSignatures).slice(-200);
      localStorage.setItem(getExecStorageKey(), JSON.stringify(arr));
    } catch (_) {}
  }

  // ---------------------------------------------------------------------------
  // Utilities & Bridge RPC
  // ---------------------------------------------------------------------------

  function nowTime() {
    const d = new Date();
    return d.toTimeString().slice(0, 8);
  }

  function addLog(msg) {
    logs.unshift(`[${nowTime()}] ${msg}`);
    if (logs.length > 40) logs = logs.slice(0, 40);
    renderLogBox();
  }

  let toastTimer = null;
  function showToast(msg) {
    let el = document.querySelector(".wla-toast");
    if (!el) {
      el = document.createElement("div");
      el.className = "wla-toast";
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.style.opacity = "1";
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      if (el) el.style.opacity = "0";
    }, 3200);
  }

  function hashString(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) {
      h ^= str.charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return (h >>> 0).toString(36);
  }

  function isExtensionContextValid() {
    try {
      return Boolean(typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.id);
    } catch (_) {
      return false;
    }
  }

  let healthIntervalId = null;
  let domObserver = null;

  function handleContextInvalidated() {
    if (healthIntervalId) {
      clearInterval(healthIntervalId);
      healthIntervalId = null;
    }
    if (domObserver) {
      domObserver.disconnect();
      domObserver = null;
    }
    bridgeState.online = false;
    bridgeState.lastError = "扩展已重新加载，请按 F5 刷新当前 Web AI 页面。";
    updateDockStatus();
  }

  function loadSettings() {
    return new Promise((resolve) => {
      if (!isExtensionContextValid()) {
        handleContextInvalidated();
        resolve(settings);
        return;
      }
      try {
        chrome.storage.local.get(null, (res) => {
          if (chrome.runtime.lastError) {
            resolve(settings);
            return;
          }
          const stored = res || {};
          let merged = { ...DEFAULT_SETTINGS, ...stored };
          // One-time upgrade from v1 defaults to v2 Full-Power defaults
          if ((stored.configVersion || 0) < CONFIG_VERSION) {
            merged = {
              ...merged,
              configVersion: CONFIG_VERSION,
              autoRunRead: DEFAULT_SETTINGS.autoRunRead,
              autoRunWrite: DEFAULT_SETTINGS.autoRunWrite,
              autoRunExec: DEFAULT_SETTINGS.autoRunExec,
              autoSubmit: DEFAULT_SETTINGS.autoSubmit,
              maxAutoSteps: DEFAULT_SETTINGS.maxAutoSteps,
            };
            try {
              chrome.storage.local.set(merged);
            } catch (_) {}
          }
          if (!merged.token && LOCAL_DEFAULTS.token) {
            merged.token = LOCAL_DEFAULTS.token;
          }
          settings = merged;
          resolve(settings);
        });
      } catch (_) {
        handleContextInvalidated();
        resolve(settings);
      }
    });
  }

  function saveSettings(partial) {
    settings = { ...settings, ...partial };
    return new Promise((resolve) => {
      if (!isExtensionContextValid()) {
        handleContextInvalidated();
        resolve(settings);
        return;
      }
      try {
        chrome.storage.local.set(partial, () => resolve(settings));
      } catch (_) {
        handleContextInvalidated();
        resolve(settings);
      }
    });
  }

  function bridgeRequest(endpoint, method = "GET", body = undefined, timeoutMs = undefined) {
    return new Promise((resolve) => {
      if (!isExtensionContextValid()) {
        handleContextInvalidated();
        resolve({ ok: false, status: 0, error: "扩展已重新加载，请按 F5 刷新当前页面。" });
        return;
      }
      try {
        chrome.runtime.sendMessage(
          {
            type: "WLA_BRIDGE_REQUEST",
            bridgeUrl: settings.bridgeUrl,
            token: settings.token,
            endpoint,
            method,
            body,
            timeoutMs,
          },
          (resp) => {
            if (chrome.runtime.lastError) {
              resolve({ ok: false, status: 0, error: chrome.runtime.lastError.message });
            } else {
              resolve(resp || { ok: false, status: 0, error: "Empty response from extension background." });
            }
          }
        );
      } catch (_) {
        handleContextInvalidated();
        resolve({ ok: false, status: 0, error: "扩展已重新加载，请按 F5 刷新当前页面。" });
      }
    });
  }

  async function refreshBridgeStatus(silent = false) {
    if (!settings.token) {
      bridgeState.online = false;
      bridgeState.lastError = "请先填入本地 Bridge 启动时显示的 Auth Token。";
      updateDockStatus();
      return false;
    }
    const resp = await bridgeRequest("/status", "GET");
    if (resp.ok && resp.data) {
      bridgeState.online = true;
      bridgeState.workspace = resp.data.workspace || "";
      bridgeState.workspaceName = resp.data.workspace_name || "";
      bridgeState.allowShell = Boolean(resp.data.allow_shell);
      bridgeState.fullAccess = Boolean(resp.data.full_access);
      bridgeState.lockWorkspace = Boolean(resp.data.lock_workspace);
      bridgeState.undoCount = Number(resp.data.undo_count || 0);
      bridgeState.toolsCount = Number(resp.data.tools_count || 16);
      bridgeState.lastError = "";
      if (!silent) addLog(`已连接工作目录: ${bridgeState.workspaceName}`);
    } else {
      bridgeState.online = false;
      bridgeState.lastError = resp.error || "连接失败";
      if (!silent) addLog(`Bridge 连接失败: ${bridgeState.lastError}`);
    }
    updateDockStatus();
    return bridgeState.online;
  }

  // ---------------------------------------------------------------------------
  // Web AI DOM Helpers (verified on both /chat/classic and /chat/agent)
  // ---------------------------------------------------------------------------

  function isVisible(el) {
    if (!el) return false;
    const rect = el.getBoundingClientRect();
    const style = window.getComputedStyle(el);
    return (
      rect.width > 10 &&
      rect.height > 20 &&
      style.display !== "none" &&
      style.visibility !== "hidden" &&
      style.opacity !== "0"
    );
  }

  function findComposerInput() {
    if (settings.customInputSelector) {
      try {
        const custom = document.querySelector(settings.customInputSelector);
        if (custom) return custom;
      } catch (_) {}
    }

    const candidates = [
      'textarea[name="prompt-textarea"]',
      'textarea[data-slot="composer-field"]',
      'form textarea',
      '[contenteditable="true"][role="textbox"]',
      'textarea',
    ];
    for (const sel of candidates) {
      const nodes = document.querySelectorAll(sel);
      for (const el of nodes) {
        if (el.closest(".wla-root") || el.closest(".wla-card")) continue;
        if (isVisible(el)) return el;
      }
    }
    return null;
  }

  function findSubmitButton(inputEl) {
    if (settings.customSubmitSelector) {
      try {
        const custom = document.querySelector(settings.customSubmitSelector);
        if (custom && !custom.disabled) return custom;
      } catch (_) {}
    }

    const scope = (inputEl && inputEl.closest("form")) || document;
    const submitSelectors = [
      'button[type="submit"]:not([disabled])',
      'button[aria-label*="Submit" i]:not([disabled])',
      'button[aria-label*="Send" i]:not([disabled])',
      'button[aria-label*="发送"]:not([disabled])',
      'button[aria-label*="提交"]:not([disabled])',
    ];
    for (const sel of submitSelectors) {
      const btn = scope.querySelector(sel);
      if (btn && !btn.closest(".wla-root") && !btn.closest(".wla-card")) {
        return btn;
      }
    }
    return null;
  }

  function isWebChatStreaming() {
    const input = findComposerInput();
    const scope = (input && input.closest("form")) || document;
    const buttons = scope.querySelectorAll("button");
    for (const btn of buttons) {
      if (btn.closest(".wla-root") || btn.closest(".wla-card")) continue;
      const label = (btn.getAttribute("aria-label") || "").toLowerCase();
      const testid = (btn.getAttribute("data-testid") || "").toLowerCase();
      const text = (btn.textContent || "").trim().toLowerCase();
      if (
        label.includes("stop") ||
        label.includes("停止") ||
        label.includes("abort") ||
        testid.includes("stop") ||
        text === "stop" ||
        text === "停止"
      ) {
        return true;
      }
    }
    return false;
  }

  function setInputText(el, text) {
    el.focus();
    if (el.tagName === "TEXTAREA" || el.tagName === "INPUT") {
      const proto =
        el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
      if (setter) {
        setter.call(el, text);
      } else {
        el.value = text;
      }
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
    } else if (el.isContentEditable) {
      el.textContent = text;
      el.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: text }));
    }
  }

  function getInputText(el) {
    if (!el) return "";
    return el.tagName === "TEXTAREA" || el.tagName === "INPUT" ? el.value : el.textContent || "";
  }

  async function fillAndOptionallySubmit(text, shouldSubmit) {
    const input = findComposerInput();
    if (!input) {
      showToast("未找到 Web AI 输入框，请检查是否处于聊天页面或配置高级选择器。");
      addLog("错误: 未找到 Web AI 输入框");
      return false;
    }

    setInputText(input, text);
    if (!shouldSubmit) {
      showToast("工具结果已填入输入框");
      return true;
    }

    // Arm auto-run when user or extension submits a fresh message
    armedForAutoRun = true;
    await new Promise((r) => setTimeout(r, 90));
    const submitBtn = findSubmitButton(input);
    if (submitBtn) {
      submitBtn.click();
    } else {
      input.dispatchEvent(
        new KeyboardEvent("keydown", {
          key: "Enter",
          code: "Enter",
          keyCode: 13,
          which: 13,
          bubbles: true,
          cancelable: true,
        })
      );
    }

    await new Promise((r) => setTimeout(r, 200));
    if (getInputText(input).trim().length > 0) {
      showToast("结果已填入输入框，请手动点击发送（或按回车）");
      return false;
    }
    return true;
  }

  // ---------------------------------------------------------------------------
  // Floating Dock UI
  // ---------------------------------------------------------------------------

  let dockEls = {};

  function buildFloatingDock() {
    if (document.querySelector(".wla-dock-wrap")) return;

    const wrap = document.createElement("div");
    wrap.className = "wla-root wla-dock-wrap";

    wrap.innerHTML = `
      <div class="wla-pill-row">
        <button type="button" class="wla-stop-pill" id="wla-stop-btn" title="一键紧急暂停/恢复全自动工具执行">⏹ 暂停自动</button>
        <button type="button" class="wla-pill" id="wla-pill-btn" title="点击展开/收起 Web Local Agent 面板">
          <span class="wla-dot" id="wla-pill-dot"></span>
          <span id="wla-pill-label">Local Agent · 未连接</span>
        </button>
      </div>

      <div class="wla-panel hidden" id="wla-panel">
        <div class="wla-header">
          <div class="wla-title">
            <span class="wla-dot" id="wla-head-dot"></span>
            <span>Web Local Agent v2</span>
          </div>
          <button type="button" class="wla-icon-btn" id="wla-close-btn">收起</button>
        </div>

        <div class="wla-section">
          <div class="wla-status-box" id="wla-status-box">正在检测本地 Bridge...</div>
        </div>

        <div class="wla-section">
          <label class="wla-label">权限模式一键切换</label>
          <div class="wla-row">
            <button type="button" class="wla-btn wla-btn-primary" id="wla-preset-full" style="flex:1;">🚀 全能自动模式</button>
            <button type="button" class="wla-btn" id="wla-preset-safe" style="flex:1;">🛡 安全确认模式</button>
          </div>
        </div>

        <div class="wla-section">
          <label class="wla-label">Bridge 地址 & Auth Token</label>
          <div class="wla-row" style="margin-bottom:6px;">
            <input class="wla-input" id="wla-url-input" placeholder="http://127.0.0.1:18765" />
          </div>
          <div class="wla-row">
            <input class="wla-input" id="wla-token-input" type="password" placeholder="已自动预填，一般无需修改" />
            <button type="button" class="wla-btn wla-btn-primary" id="wla-connect-btn">连接</button>
          </div>
        </div>

        <div class="wla-section">
          <label class="wla-label">默认工作目录（全盘模式下支持任意绝对路径）</label>
          <div class="wla-row">
            <input class="wla-input" id="wla-ws-input" placeholder="例如 C:\\Projects\\my-app" />
            <button type="button" class="wla-btn" id="wla-ws-pick-btn" title="打开系统文件夹选择窗口">选择…</button>
            <button type="button" class="wla-btn" id="wla-ws-btn">切换</button>
          </div>
        </div>

        <div class="wla-divider"></div>

        <div class="wla-section">
          <label class="wla-label">细粒度权限控制（步数: <span id="wla-step-count">0</span>/<span id="wla-step-max">30</span>）</label>
          <div class="wla-toggle-list">
            <label class="wla-toggle">
              <span>全盘访问（允许读写 C:/D: 任意路径）</span>
              <input type="checkbox" id="wla-full-access" />
            </label>
            <label class="wla-toggle">
              <span>自动执行只读/联网/文档解析工具</span>
              <input type="checkbox" id="wla-auto-read" />
            </label>
            <label class="wla-toggle">
              <span>执行后自动回填结果并发送给 Web AI</span>
              <input type="checkbox" id="wla-auto-submit" />
            </label>
            <label class="wla-toggle">
              <span>自动执行文件修改/移动/删除<span class="wla-warn-tag">可Undo</span></span>
              <input type="checkbox" id="wla-auto-write" />
            </label>
            <label class="wla-toggle">
              <span>自动执行 Python / Shell / 桌面控制<span class="wla-warn-tag">全能</span></span>
              <input type="checkbox" id="wla-auto-exec" />
            </label>
          </div>
        </div>

        <div class="wla-section">
          <div class="wla-row" style="flex-wrap:wrap;">
            <button type="button" class="wla-btn wla-btn-primary" id="wla-copy-prompt-btn" style="flex:1;">复制 System Prompt</button>
            <button type="button" class="wla-btn" id="wla-inject-prompt-btn" style="flex:1;">快捷启动对话</button>
          </div>
          <div class="wla-row" style="margin-top:6px;">
            <button type="button" class="wla-btn" id="wla-undo-btn" style="flex:1;">撤销上次文件改动 (<span id="wla-undo-count">0</span>)</button>
            <button type="button" class="wla-btn" id="wla-reset-steps-btn">重置步数</button>
          </div>
        </div>

        <div class="wla-divider"></div>

        <details class="wla-details wla-section">
          <summary>高级设置（自定义步数上限 & DOM 选择器）</summary>
          <div style="margin-top:8px; display:flex; flex-direction:column; gap:6px;">
            <div>
              <label class="wla-label">单轮最大连续自动步数</label>
              <input class="wla-input" id="wla-max-steps-input" type="number" min="1" max="50" />
            </div>
            <div>
              <label class="wla-label">自定义输入框选择器（留空使用默认）</label>
              <input class="wla-input" id="wla-input-sel" placeholder='textarea[name="prompt-textarea"]' />
            </div>
            <div>
              <label class="wla-label">自定义发送按钮选择器（留空使用默认）</label>
              <input class="wla-input" id="wla-submit-sel" placeholder='button[type="submit"]' />
            </div>
            <button type="button" class="wla-btn" id="wla-save-adv-btn">保存高级设置</button>
          </div>
        </details>

        <div class="wla-section" style="margin-bottom:0;">
          <label class="wla-label">最近执行日志</label>
          <div class="wla-log" id="wla-log-box">暂无记录</div>
        </div>
      </div>
    `;

    document.body.appendChild(wrap);

    dockEls = {
      stopBtn: wrap.querySelector("#wla-stop-btn"),
      pillBtn: wrap.querySelector("#wla-pill-btn"),
      pillDot: wrap.querySelector("#wla-pill-dot"),
      pillLabel: wrap.querySelector("#wla-pill-label"),
      panel: wrap.querySelector("#wla-panel"),
      headDot: wrap.querySelector("#wla-head-dot"),
      closeBtn: wrap.querySelector("#wla-close-btn"),
      statusBox: wrap.querySelector("#wla-status-box"),
      presetFull: wrap.querySelector("#wla-preset-full"),
      presetSafe: wrap.querySelector("#wla-preset-safe"),
      urlInput: wrap.querySelector("#wla-url-input"),
      tokenInput: wrap.querySelector("#wla-token-input"),
      connectBtn: wrap.querySelector("#wla-connect-btn"),
      wsInput: wrap.querySelector("#wla-ws-input"),
      wsPickBtn: wrap.querySelector("#wla-ws-pick-btn"),
      wsBtn: wrap.querySelector("#wla-ws-btn"),
      stepCount: wrap.querySelector("#wla-step-count"),
      stepMax: wrap.querySelector("#wla-step-max"),
      fullAccess: wrap.querySelector("#wla-full-access"),
      autoRead: wrap.querySelector("#wla-auto-read"),
      autoSubmit: wrap.querySelector("#wla-auto-submit"),
      autoWrite: wrap.querySelector("#wla-auto-write"),
      autoExec: wrap.querySelector("#wla-auto-exec"),
      copyPromptBtn: wrap.querySelector("#wla-copy-prompt-btn"),
      injectPromptBtn: wrap.querySelector("#wla-inject-prompt-btn"),
      undoBtn: wrap.querySelector("#wla-undo-btn"),
      undoCount: wrap.querySelector("#wla-undo-count"),
      resetStepsBtn: wrap.querySelector("#wla-reset-steps-btn"),
      maxStepsInput: wrap.querySelector("#wla-max-steps-input"),
      inputSel: wrap.querySelector("#wla-input-sel"),
      submitSel: wrap.querySelector("#wla-submit-sel"),
      saveAdvBtn: wrap.querySelector("#wla-save-adv-btn"),
      logBox: wrap.querySelector("#wla-log-box"),
    };

    syncInputsFromSettings();
    bindDockEvents();
  }

  function syncInputsFromSettings() {
    if (!dockEls.urlInput) return;
    dockEls.urlInput.value = settings.bridgeUrl;
    dockEls.tokenInput.value = settings.token;
    dockEls.autoRead.checked = settings.autoRunRead;
    dockEls.autoSubmit.checked = settings.autoSubmit;
    dockEls.autoWrite.checked = settings.autoRunWrite;
    dockEls.autoExec.checked = settings.autoRunExec;
    dockEls.maxStepsInput.value = String(settings.maxAutoSteps);
    dockEls.stepMax.textContent = String(settings.maxAutoSteps);
    dockEls.inputSel.value = settings.customInputSelector;
    dockEls.submitSel.value = settings.customSubmitSelector;
  }

  function setPanelVisible(visible) {
    panelOpen = visible;
    if (dockEls.panel) {
      dockEls.panel.classList.toggle("hidden", !visible);
    }
  }

  function updateDockStatus() {
    if (!dockEls.pillDot) return;
    dockEls.pillDot.classList.toggle("online", bridgeState.online);
    dockEls.headDot.classList.toggle("online", bridgeState.online);
    dockEls.stepCount.textContent = String(autoStepCount);
    dockEls.stepMax.textContent = String(settings.maxAutoSteps);
    dockEls.undoCount.textContent = String(bridgeState.undoCount);
    dockEls.undoBtn.disabled = !bridgeState.online || bridgeState.undoCount <= 0;
    dockEls.fullAccess.checked = bridgeState.fullAccess;
    dockEls.fullAccess.disabled = !bridgeState.online || bridgeState.lockWorkspace;

    dockEls.stopBtn.classList.toggle("paused", autoPaused);
    dockEls.stopBtn.textContent = autoPaused ? "▶ 恢复自动" : "⏹ 暂停自动";
    dockEls.stopBtn.style.display = bridgeState.online ? "inline-flex" : "none";

    if (bridgeState.online) {
      const modeTag = bridgeState.fullAccess ? "全能" : "沙箱";
      dockEls.pillLabel.textContent = `${modeTag} Agent · ${bridgeState.workspaceName || "已连接"}`;
      dockEls.statusBox.className = "wla-status-box ok";
      dockEls.statusBox.textContent = `已连接 (${bridgeState.toolsCount} 工具 | ${
        bridgeState.fullAccess ? "全盘访问" : "目录沙箱"
      }) | 目录: ${bridgeState.workspace}${bridgeState.allowShell ? "" : " (Shell 已禁用)"}`;
      if (!dockEls.wsInput.matches(":focus")) {
        dockEls.wsInput.value = bridgeState.workspace;
      }
      dockEls.wsInput.disabled = bridgeState.lockWorkspace;
      dockEls.wsPickBtn.disabled = bridgeState.lockWorkspace;
      dockEls.wsBtn.disabled = bridgeState.lockWorkspace;
    } else {
      dockEls.pillLabel.textContent = "Local Agent · 未连接";
      dockEls.statusBox.className = "wla-status-box err";
      dockEls.statusBox.textContent = bridgeState.lastError || "未连接到本地 Bridge";
    }
  }

  function renderLogBox() {
    if (!dockEls.logBox) return;
    if (logs.length === 0) {
      dockEls.logBox.textContent = "暂无记录";
      return;
    }
    dockEls.logBox.innerHTML = "";
    for (const line of logs) {
      const div = document.createElement("div");
      div.className = "wla-log-entry";
      div.textContent = line;
      dockEls.logBox.appendChild(div);
    }
  }

  function bindDockEvents() {
    dockEls.stopBtn.addEventListener("click", () => {
      autoPaused = !autoPaused;
      updateDockStatus();
      showToast(autoPaused ? "已紧急暂停自动执行（仍可手动点击卡片执行）" : "已恢复自动执行循环");
      addLog(autoPaused ? "用户暂停了自动执行" : "用户恢复了自动执行");
    });

    dockEls.pillBtn.addEventListener("click", () => {
      setPanelVisible(!panelOpen);
      if (panelOpen) refreshBridgeStatus(true);
    });
    dockEls.closeBtn.addEventListener("click", () => setPanelVisible(false));

    dockEls.presetFull.addEventListener("click", async () => {
      autoPaused = false;
      await saveSettings({
        autoRunRead: true,
        autoRunWrite: true,
        autoRunExec: true,
        autoSubmit: true,
        maxAutoSteps: 50,
      });
      if (bridgeState.online && !bridgeState.lockWorkspace) {
        await bridgeRequest("/mode", "POST", { full_access: true });
        await refreshBridgeStatus(true);
      }
      syncInputsFromSettings();
      updateDockStatus();
      showToast("已切换至 🚀 全能自动模式（全盘访问 + 16 工具全自动）");
    });

    dockEls.presetSafe.addEventListener("click", async () => {
      autoPaused = false;
      await saveSettings({
        autoRunRead: true,
        autoRunWrite: false,
        autoRunExec: false,
        autoSubmit: true,
        maxAutoSteps: 12,
      });
      if (bridgeState.online && !bridgeState.lockWorkspace) {
        await bridgeRequest("/mode", "POST", { full_access: false });
        await refreshBridgeStatus(true);
      }
      syncInputsFromSettings();
      updateDockStatus();
      showToast("已切换至 🛡 安全确认模式（单目录沙箱 + 写/命令需确认）");
    });

    dockEls.fullAccess.addEventListener("change", async () => {
      const want = dockEls.fullAccess.checked;
      const resp = await bridgeRequest("/mode", "POST", { full_access: want });
      if (resp.ok) {
        await refreshBridgeStatus(true);
        showToast(want ? "已开启全盘访问模式" : "已切换回单工作目录沙箱模式");
      } else {
        dockEls.fullAccess.checked = bridgeState.fullAccess;
        showToast(`切换失败: ${resp.error || "未知错误"}`);
      }
    });

    dockEls.connectBtn.addEventListener("click", async () => {
      await saveSettings({
        bridgeUrl: dockEls.urlInput.value.trim() || DEFAULT_SETTINGS.bridgeUrl,
        token: dockEls.tokenInput.value.trim(),
      });
      const ok = await refreshBridgeStatus(false);
      showToast(ok ? "本地 Bridge 连接成功！" : "连接失败，请检查 Token 与 Bridge 进程");
    });

    dockEls.wsPickBtn.addEventListener("click", async () => {
      if (!bridgeState.online) {
        showToast("请先确认本地 Bridge 已连接");
        return;
      }
      dockEls.wsPickBtn.disabled = true;
      showToast("请在弹出的 Windows 窗口中选择文件夹…");
      const resp = await bridgeRequest("/pick-workspace", "POST", {}, 125000);
      dockEls.wsPickBtn.disabled = bridgeState.lockWorkspace;
      if (resp.ok && resp.data && resp.data.workspace) {
        addLog(`已选择工作目录: ${resp.data.workspace}`);
        showToast(`工作目录已切换至 ${resp.data.workspace_name}`);
        await refreshBridgeStatus(true);
      } else if (resp.data && resp.data.cancelled) {
        showToast("已取消文件夹选择");
      } else {
        showToast(`选择失败: ${resp.error || "未知错误"}`);
      }
    });

    dockEls.wsBtn.addEventListener("click", async () => {
      const newWs = dockEls.wsInput.value.trim();
      if (!newWs) return;
      const resp = await bridgeRequest("/workspace", "POST", { workspace: newWs });
      if (resp.ok && resp.data) {
        addLog(`已切换工作目录: ${resp.data.workspace}`);
        showToast(`工作目录已切换至 ${resp.data.workspace_name}`);
        await refreshBridgeStatus(true);
      } else {
        showToast(`切换失败: ${resp.error || "未知错误"}`);
      }
    });

    dockEls.autoRead.addEventListener("change", () =>
      saveSettings({ autoRunRead: dockEls.autoRead.checked })
    );
    dockEls.autoSubmit.addEventListener("change", () =>
      saveSettings({ autoSubmit: dockEls.autoSubmit.checked })
    );
    dockEls.autoWrite.addEventListener("change", () =>
      saveSettings({ autoRunWrite: dockEls.autoWrite.checked })
    );
    dockEls.autoExec.addEventListener("change", () =>
      saveSettings({ autoRunExec: dockEls.autoExec.checked })
    );

    dockEls.copyPromptBtn.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(SYSTEM_PROMPT);
        showToast("已复制 Web AI System Prompt！可粘贴到 Web AI 设置 → 系统提示词");
      } catch (_) {
        showToast("剪贴板写入失败，请从 prompts/system_prompt.md 复制");
      }
    });

    dockEls.injectPromptBtn.addEventListener("click", async () => {
      const kickoff =
        SYSTEM_PROMPT +
        "\n\n---\n现在请先调用 `system_info`（scope=summary）和 `list_dir` 熟悉当前电脑环境和工作目录，然后告诉我你已就绪，等待我的任务指令。";
      const input = findComposerInput();
      if (!input) {
        showToast("请先打开 Web AI 聊天界面");
        return;
      }
      setInputText(input, kickoff);
      showToast("已将协议填入输入框，按回车发送即可启动本地 Agent 模式！");
      setPanelVisible(false);
    });

    dockEls.undoBtn.addEventListener("click", async () => {
      const resp = await bridgeRequest("/undo", "POST", {});
      if (resp.ok && resp.data) {
        addLog(`Undo: ${resp.data.message}`);
        showToast(resp.data.message);
        await refreshBridgeStatus(true);
      } else {
        showToast(resp.error || "无可撤销的操作");
      }
    });

    dockEls.resetStepsBtn.addEventListener("click", () => {
      autoStepCount = 0;
      updateDockStatus();
      showToast("自动连续步数计数已重置为 0");
    });

    dockEls.saveAdvBtn.addEventListener("click", async () => {
      const maxSteps = Math.max(1, Math.min(200, Number(dockEls.maxStepsInput.value) || 50));
      await saveSettings({
        maxAutoSteps: maxSteps,
        customInputSelector: dockEls.inputSel.value.trim(),
        customSubmitSelector: dockEls.submitSel.value.trim(),
      });
      updateDockStatus();
      showToast("高级设置已保存");
    });
  }

  // ---------------------------------------------------------------------------
  // Inline Tool-Call Card Rendering & Execution
  // ---------------------------------------------------------------------------

  function isAutoAllowed(calls) {
    for (const c of calls) {
      if (c.risk === "read" && !settings.autoRunRead) return false;
      if (c.risk === "write" && !settings.autoRunWrite) return false;
      if (c.risk === "exec" && !settings.autoRunExec) return false;
    }
    return true;
  }

  function buildCallPreviewText(call) {
    const a = call.args || {};
    if (call.tool === "edit_file") {
      return `--- OLD ---\n${a.old || ""}\n+++ NEW +++\n${a.new || ""}`;
    }
    if (call.tool === "write_file") {
      const content = String(a.content || "");
      return content.length > 1500 ? content.slice(0, 1500) + "\n... (已折叠预览)" : content;
    }
    if (call.tool === "run_command") {
      return `$ ${a.command || ""}${a.cwd ? `  (cwd: ${a.cwd})` : ""}`;
    }
    if (call.tool === "run_python") {
      const code = String(a.code || "");
      return code.length > 1500 ? code.slice(0, 1500) + "\n... (已折叠预览)" : code;
    }
    if (call.tool === "move_or_copy") {
      return `${a.mode || "move"}: ${a.src || "?"}  -->  ${a.dst || "?"}`;
    }
    return "";
  }

  function renderCard(record) {
    if (!record.card) {
      record.card = document.createElement("div");
      record.card.className = "wla-card";
      record.pre.insertAdjacentElement("afterend", record.card);
    }
    const card = record.card;
    const calls = record.calls;
    const hasHighRisk = calls.some((c) => c.risk !== "read");

    let statusText = "待确认";
    let statusClass = "";
    if (record.running) {
      statusText = "正在本机执行...";
    } else if (record.executed) {
      const allOk = record.results.every((r) => r.ok);
      statusText = allOk ? "执行完成" : "部分或全部失败";
      statusClass = allOk ? "ok" : "err";
    } else if (record.skipped) {
      statusText = "已跳过";
    } else if (!record.settled) {
      statusText = "等待模型输出结束...";
    } else if (record.historical) {
      statusText = "历史消息（手动触发）";
    } else if (record.pausedByLimit) {
      statusText = `已达连续自动步数上限 (${settings.maxAutoSteps})，请手动确认`;
    } else if (hasHighRisk) {
      statusText = "含写入/命令操作，请确认后执行";
    }

    card.innerHTML = "";

    const head = document.createElement("div");
    head.className = "wla-card-head";
    const title = document.createElement("div");
    title.className = "wla-card-title";
    title.textContent = `⚡ 本地工具调用 (${calls.length})`;
    const st = document.createElement("div");
    st.className = `wla-card-status ${statusClass}`;
    st.textContent = statusText;
    head.appendChild(title);
    head.appendChild(st);
    card.appendChild(head);

    const list = document.createElement("div");
    list.className = "wla-call-list";
    calls.forEach((call, idx) => {
      const item = document.createElement("div");
      item.className = "wla-call-item";

      const meta = document.createElement("div");
      meta.className = "wla-call-meta";

      const badge = document.createElement("span");
      badge.className = `wla-badge wla-badge-${call.risk}`;
      badge.textContent = call.risk.toUpperCase();

      const tname = document.createElement("span");
      tname.className = "wla-tool-name";
      tname.textContent = call.tool;

      const sum = document.createElement("span");
      sum.className = "wla-tool-summary";
      sum.textContent = Parser.summarizeCall(call);

      meta.appendChild(badge);
      meta.appendChild(tname);
      meta.appendChild(sum);
      item.appendChild(meta);

      const preview = buildCallPreviewText(call);
      if (preview && !record.executed) {
        const det = document.createElement("details");
        det.className = "wla-details";
        det.style.marginTop = "5px";
        if (call.risk === "exec") det.open = true;
        const sm = document.createElement("summary");
        sm.textContent = call.risk === "exec" ? "即将执行的命令" : "预览写入/修改内容";
        const pre = document.createElement("div");
        pre.className = "wla-preview";
        pre.textContent = preview;
        det.appendChild(sm);
        det.appendChild(pre);
        item.appendChild(det);
      }

      if (record.results && record.results[idx]) {
        const r = record.results[idx];
        const det = document.createElement("details");
        det.className = "wla-details";
        det.style.marginTop = "5px";
        if (!r.ok) det.open = true;
        const sm = document.createElement("summary");
        sm.textContent = r.ok
          ? `查看返回结果 (OK · ${r.elapsed_ms ?? 0}ms)`
          : `查看错误信息 (ERROR)`;
        const pre = document.createElement("div");
        pre.className = "wla-preview";
        pre.textContent = r.ok ? r.output || "(无输出)" : r.error || "Unknown error";
        det.appendChild(sm);
        det.appendChild(pre);
        item.appendChild(det);
      }

      list.appendChild(item);
    });
    card.appendChild(list);

    const actions = document.createElement("div");
    actions.className = "wla-card-actions";

    const runAndSendBtn = document.createElement("button");
    runAndSendBtn.type = "button";
    runAndSendBtn.className = "wla-btn wla-btn-primary";
    runAndSendBtn.textContent = record.executed ? "重新执行并回传" : "执行并回传给 Web AI";
    runAndSendBtn.disabled = record.running;
    runAndSendBtn.addEventListener("click", () => {
      autoStepCount = 0; // Manual user confirmation resets fuse
      executeRecord(record, { submitBack: true, manual: true });
    });

    const runOnlyBtn = document.createElement("button");
    runOnlyBtn.type = "button";
    runOnlyBtn.className = "wla-btn";
    runOnlyBtn.textContent = "仅执行（不自动发送）";
    runOnlyBtn.disabled = record.running;
    runOnlyBtn.addEventListener("click", () => {
      executeRecord(record, { submitBack: false, manual: true });
    });

    actions.appendChild(runAndSendBtn);
    actions.appendChild(runOnlyBtn);

    if (record.executed && record.formattedFeedback) {
      const refillBtn = document.createElement("button");
      refillBtn.type = "button";
      refillBtn.className = "wla-btn";
      refillBtn.textContent = "重新填入输入框";
      refillBtn.addEventListener("click", () => {
        fillAndOptionallySubmit(record.formattedFeedback, false);
      });
      actions.appendChild(refillBtn);
    } else if (!record.skipped) {
      const skipBtn = document.createElement("button");
      skipBtn.type = "button";
      skipBtn.className = "wla-btn wla-btn-danger";
      skipBtn.textContent = "跳过";
      skipBtn.disabled = record.running;
      skipBtn.addEventListener("click", () => {
        record.skipped = true;
        renderCard(record);
      });
      actions.appendChild(skipBtn);
    }

    card.appendChild(actions);
  }

  async function executeRecord(record, { submitBack, manual }) {
    if (record.running || isExecutingBatch) return;
    if (!bridgeState.online) {
      const ok = await refreshBridgeStatus(true);
      if (!ok) {
        showToast("本地 Bridge 未连接，请先启动 start_bridge.bat 并在右上角面板填入 Token");
        setPanelVisible(true);
        return;
      }
    }

    isExecutingBatch = true;
    record.running = true;
    record.skipped = false;
    record.pausedByLimit = false;
    renderCard(record);

    let resp;
    try {
      const payloadCalls = record.calls.map((c) => ({ tool: c.tool, args: c.args }));
      resp = await bridgeRequest("/batch", "POST", { calls: payloadCalls }, 620000);
    } finally {
      record.running = false;
      isExecutingBatch = false;
    }

    if (!resp.ok || !resp.data || !Array.isArray(resp.data.results)) {
      record.executed = true;
      record.results = record.calls.map((c) => ({
        ok: false,
        tool: c.tool,
        error: resp.error || "Bridge 请求失败",
      }));
      addLog(`执行失败: ${resp.error || "Bridge error"}`);
      renderCard(record);
      showToast(`本地执行失败: ${resp.error || "请检查 Bridge"}`);
      return;
    }

    record.executed = true;
    record.results = resp.data.results;
    markSignatureExecuted(record.signature);
    if (!manual) {
      autoStepCount += 1;
    }

    // Update undo count from last tool result if present
    const lastRes = record.results[record.results.length - 1];
    if (lastRes && typeof lastRes.undo_count === "number") {
      bridgeState.undoCount = lastRes.undo_count;
    }
    updateDockStatus();

    const okCount = record.results.filter((r) => r.ok).length;
    addLog(`完成 ${record.calls.map((c) => c.tool).join(", ")} (${okCount}/${record.results.length} OK)`);

    record.formattedFeedback = Parser.formatResultsForChat(record.calls, record.results);
    renderCard(record);

    if (submitBack) {
      await fillAndOptionallySubmit(record.formattedFeedback, true);
    } else {
      await fillAndOptionallySubmit(record.formattedFeedback, false);
    }
  }

  // ---------------------------------------------------------------------------
  // DOM Scanning & Streaming Settlement Observer
  // ---------------------------------------------------------------------------

  function extractCodeBlockInfo(preEl) {
    const codeEl = preEl.querySelector("code");
    const text = (codeEl ? codeEl.textContent : preEl.textContent) || "";
    const classStr = `${preEl.className || ""} ${(codeEl && codeEl.className) || ""}`.toLowerCase();
    const isAgentFence = classStr.includes("agent-tool") || classStr.includes("language-agent-tool");
    return { text, isAgentFence };
  }

  function isLatestToolBlockInChat(preEl) {
    // 1. Must be inside the very last message block of Web AI's chat feed (if feed exists)
    const feed = document.querySelector(".chat-messages-content");
    if (feed && feed.contains(preEl)) {
      const msgItems = Array.from(feed.children).filter((el) => (el.textContent || "").trim().length > 0);
      if (msgItems.length > 0) {
        const lastMsg = msgItems[msgItems.length - 1];
        if (!lastMsg.contains(preEl)) {
          return false;
        }
      }
    }
    // 2. Also must be the last recognized non-thinking tool <pre> block on the page
    const allToolCards = Array.from(document.querySelectorAll(".wla-card"));
    const rec = blockRecords.get(preEl);
    if (rec && rec.card && allToolCards.length > 0) {
      if (allToolCards[allToolCards.length - 1] !== rec.card) {
        return false;
      }
    }
    return true;
  }

  function scheduleSettleCheck(record) {
    clearTimeout(record.settleTimer);
    record.settleTimer = setTimeout(() => {
      if (!document.contains(record.pre)) {
        activeRecords.delete(record);
        return;
      }

      if (isWebChatStreaming()) {
        // Real live streaming observed -> arm this turn cleanly!
        armedForAutoRun = true;
        scheduleSettleCheck(record);
        return;
      }

      if (Date.now() - record.lastChangedAt < 350) {
        scheduleSettleCheck(record);
        return;
      }

      record.settled = true;
      renderCard(record);

      // Strict 5-gate guard: NEVER replay historical blocks on F5 or chat switch!
      if (
        armedForAutoRun &&
        !autoPaused &&
        !isExecutingBatch &&
        !record.historical &&
        !record.executed &&
        !record.skipped &&
        !record.running &&
        !executedSignatures.has(record.signature) &&
        isLatestToolBlockInChat(record.pre)
      ) {
        if (bridgeState.online && isAutoAllowed(record.calls)) {
          if (autoStepCount >= settings.maxAutoSteps) {
            record.pausedByLimit = true;
            renderCard(record);
            showToast(`已达到自动连续步数上限 (${settings.maxAutoSteps})，请确认后继续`);
          } else {
            executeRecord(record, { submitBack: settings.autoSubmit, manual: false });
          }
        }
      }
    }, 380);
  }

  function isInsideToolResultMessage(preEl) {
    let node = preEl.parentElement;
    for (let depth = 0; depth < 6 && node && node !== document.body; depth++) {
      const txt = node.textContent || "";
      if (txt.length > 150000) break;
      if (txt.trimStart().startsWith("[LOCAL_AGENT_RESULT]")) {
        return true;
      }
      node = node.parentElement;
    }
    return false;
  }

  function isInsideThinkingBlock(preEl) {
    // Verified on real Web AI DOM: DeepSeek '思考过程' lives inside `.chakra-collapse`
    // whose previousElementSibling text starts with '思考过程' / 'Thinking' / 'Thought'.
    let node = preEl.parentElement;
    for (let depth = 0; depth < 9 && node && node !== document.body; depth++) {
      const cls = typeof node.className === "string" ? node.className.toLowerCase() : "";
      if (cls.includes("chakra-collapse")) {
        const prevText = (node.previousElementSibling?.textContent || "").trim().toLowerCase();
        if (
          prevText.includes("思考过程") ||
          prevText.includes("thinking") ||
          prevText.includes("thought") ||
          prevText.includes("reason")
        ) {
          return true;
        }
      }
      const attrs = [
        node.getAttribute("data-testid") || "",
        node.getAttribute("aria-label") || "",
        cls,
      ]
        .join(" ")
        .toLowerCase();
      if (
        attrs.includes("think") ||
        attrs.includes("reason") ||
        attrs.includes("thought") ||
        attrs.includes("思考")
      ) {
        return true;
      }
      if (node.tagName === "DETAILS") {
        const sum = (node.querySelector("summary")?.textContent || "").toLowerCase();
        if (sum.includes("think") || sum.includes("reason") || sum.includes("思考")) {
          return true;
        }
      }
      node = node.parentElement;
    }
    return false;
  }

  function scanPreBlocks() {
    // Detect SPA route transitions (switching chats) -> disarm auto-run until user acts or live streaming occurs!
    if (location.href !== currentUrl) {
      currentUrl = location.href;
      autoStepCount = 0;
      armedForAutoRun = false;
      executedSignatures = loadExecutedSignatures();
      updateDockStatus();
    }

    // If Web AI is actively streaming right now, arm auto-run for this live response
    if (isWebChatStreaming()) {
      armedForAutoRun = true;
    }

    const pres = document.querySelectorAll("pre");
    for (const pre of pres) {
      if (
        pre.closest(".wla-root") ||
        pre.closest(".wla-card") ||
        pre.closest("form") ||
        isInsideToolResultMessage(pre) ||
        isInsideThinkingBlock(pre)
      ) {
        continue;
      }

      const { text, isAgentFence } = extractCodeBlockInfo(pre);
      if (!text.includes("<tool") && !isAgentFence) continue;

      const calls = Parser.parseToolBlock(text, { isAgentFence });
      if (!calls || calls.length === 0) continue;

      let record = blockRecords.get(pre);
      const sig = hashString(text.trim());

      if (!record) {
        // Any block discovered while NOT armed (e.g. IndexedDB history loading after F5) is strictly historical!
        const isHistorical = !armedForAutoRun || executedSignatures.has(sig);
        record = {
          pre,
          card: null,
          calls,
          rawText: text,
          signature: sig,
          historical: isHistorical,
          settled: isHistorical,
          executed: executedSignatures.has(sig),
          skipped: false,
          running: false,
          pausedByLimit: false,
          results: [],
          formattedFeedback: "",
          lastChangedAt: Date.now(),
          settleTimer: null,
        };
        blockRecords.set(pre, record);
        activeRecords.add(record);
        renderCard(record);
        if (!record.historical) {
          scheduleSettleCheck(record);
        }
      } else if (record.rawText !== text) {
        record.rawText = text;
        record.calls = calls;
        record.signature = sig;
        record.lastChangedAt = Date.now();
        record.settled = false;
        // Text actively growing -> this is live streaming!
        if (armedForAutoRun) {
          record.historical = false;
          scheduleSettleCheck(record);
        }
        renderCard(record);
      }
    }
  }

  // Arm auto-run and reset step fuse when user manually submits a new message
  document.addEventListener(
    "keydown",
    (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey && ev.isTrusted) {
        const input = findComposerInput();
        if (input && ev.target === input) {
          autoStepCount = 0;
          armedForAutoRun = true;
          updateDockStatus();
        }
      }
    },
    true
  );

  document.addEventListener(
    "click",
    (ev) => {
      if (!ev.isTrusted) return;
      const btn = ev.target && ev.target.closest ? ev.target.closest('button[type="submit"]') : null;
      if (btn && !btn.closest(".wla-root") && !btn.closest(".wla-card")) {
        autoStepCount = 0;
        armedForAutoRun = true;
        updateDockStatus();
      }
    },
    true
  );

  // Listen for toolbar icon toggle
  if (isExtensionContextValid()) {
    chrome.runtime.onMessage.addListener((msg) => {
      if (msg && msg.type === "WLA_TOGGLE_PANEL") {
        setPanelVisible(!panelOpen);
        if (panelOpen) refreshBridgeStatus(true);
      }
    });
  }

  // ---------------------------------------------------------------------------
  // Bootstrap
  // ---------------------------------------------------------------------------

  async function init() {
    await loadSettings();
    buildFloatingDock();
    await refreshBridgeStatus(true);

    // Mark pre-existing code blocks during initial hydration
    scanPreBlocks();

    let scanScheduled = false;
    domObserver = new MutationObserver(() => {
      if (!isExtensionContextValid()) {
        handleContextInvalidated();
        return;
      }
      if (scanScheduled) return;
      scanScheduled = true;
      requestAnimationFrame(() => {
        scanScheduled = false;
        scanPreBlocks();
      });
    });

    domObserver.observe(document.body, {
      childList: true,
      subtree: true,
      characterData: true,
    });

    // Periodic lightweight health refresh every 20s when tab is visible
    healthIntervalId = setInterval(() => {
      if (!isExtensionContextValid()) {
        handleContextInvalidated();
        return;
      }
      if (document.visibilityState === "visible" && settings.token) {
        refreshBridgeStatus(true);
      }
    }, 20000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
