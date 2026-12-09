/**
 * Tool-call parser & result formatter for Web Local Agent Bridge (v3.0 - 27 Tools).
 * Optimized for DeepSeek V4.1 + Codex-class batching, apply_patch, background tasks & MCP Hub.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  } else {
    root.WebAgentToolParser = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  const READ_TOOLS = new Set([
    "list_dir",
    "read_file",
    "read_document",
    "code_outline",
    "project_context",
    "search_files",
    "grep_text",
    "system_info",
    "web_fetch",
    "ocr_image",
    "list_tasks",
    "task_logs",
    "mcp_list",
  ]);
  const WRITE_TOOLS = new Set([
    "write_file",
    "edit_file",
    "apply_patch",
    "delete_file",
    "move_or_copy",
  ]);
  const EXEC_TOOLS = new Set([
    "run_command",
    "run_python",
    "start_task",
    "task_input",
    "task_kill",
    "clipboard",
    "open_path",
    "screenshot",
    "mcp_call",
  ]);
  const ALL_TOOLS = new Set([...READ_TOOLS, ...WRITE_TOOLS, ...EXEC_TOOLS]);

  const FIELD_ALIASES = {
    path: ["path", "file_path", "filepath", "file", "dir", "directory"],
    old: ["old", "old_str", "old_text", "old_content", "search", "find"],
    new: ["new", "new_str", "new_text", "new_content", "replace", "replacement"],
    content: ["content", "file_content"],
    patch: ["patch", "diff"],
    code: ["code", "script", "python", "source"],
    command: ["command", "cmd", "shell"],
    text: ["text", "value", "input"],
    body: ["body", "data", "payload"],
    arguments: ["arguments", "args", "params"],
    src: ["src", "source", "from"],
    dst: ["dst", "dest", "destination", "to"],
    mode: ["mode", "op"],
    overwrite: ["overwrite", "force"],
    url: ["url", "href", "link"],
    method: ["method"],
    headers: ["headers"],
    raw: ["raw"],
    save_to: ["save_to", "output", "out", "dest"],
    action: ["action"],
    target: ["target", "path", "url"],
    reveal: ["reveal"],
    scope: ["scope", "type"],
    max_chars: ["max_chars", "limit"],
    max_files: ["max_files"],
    page_start: ["page_start", "start_page"],
    page_end: ["page_end", "end_page"],
    query: ["query", "keyword"],
    pattern: ["pattern", "name"],
    start_line: ["start_line", "from_line", "start"],
    end_line: ["end_line", "to_line", "end"],
    depth: ["depth", "max_depth"],
    include_hidden: ["include_hidden", "hidden"],
    replace_all: ["replace_all", "all"],
    regex: ["regex", "is_regex"],
    case_sensitive: ["case_sensitive"],
    glob: ["glob", "file_glob", "include"],
    timeout: ["timeout", "timeout_sec"],
    cwd: ["cwd", "workdir"],
    task_id: ["task_id", "id"],
    tail: ["tail", "lines"],
    wait_ms: ["wait_ms"],
    server: ["server", "mcp_server"],
    mcp_tool: ["mcp_tool", "tool", "fn"],
  };

  const BODY_FIELD_ORDER = ["patch", "old", "new", "content", "code", "command", "arguments", "text", "body"];
  const SCALAR_FIELDS = [
    "path",
    "src",
    "dst",
    "mode",
    "overwrite",
    "url",
    "method",
    "headers",
    "raw",
    "save_to",
    "action",
    "target",
    "reveal",
    "scope",
    "max_chars",
    "max_files",
    "page_start",
    "page_end",
    "depth",
    "include_hidden",
    "start_line",
    "end_line",
    "replace_all",
    "pattern",
    "query",
    "regex",
    "case_sensitive",
    "glob",
    "timeout",
    "cwd",
    "task_id",
    "tail",
    "wait_ms",
    "server",
    "mcp_tool",
  ];

  const TOOL_ALIASES = {
    list_dir: "list_dir",
    ls: "list_dir",
    list_files: "list_dir",
    read_file: "read_file",
    view_file: "read_file",
    cat: "read_file",
    read_document: "read_document",
    read_doc: "read_document",
    read_pdf: "read_document",
    code_outline: "code_outline",
    repo_map: "code_outline",
    outline: "code_outline",
    project_context: "project_context",
    repo_context: "project_context",
    write_file: "write_file",
    create_file: "write_file",
    edit_file: "edit_file",
    replace_in_file: "edit_file",
    patch_file: "edit_file",
    apply_patch: "apply_patch",
    patch: "apply_patch",
    multi_edit: "apply_patch",
    delete_file: "delete_file",
    remove_file: "delete_file",
    move_or_copy: "move_or_copy",
    move_file: "move_or_copy",
    copy_file: "move_or_copy",
    mv: "move_or_copy",
    cp: "move_or_copy",
    search_files: "search_files",
    find_files: "search_files",
    grep_text: "grep_text",
    grep: "grep_text",
    search_text: "grep_text",
    run_command: "run_command",
    exec: "run_command",
    shell: "run_command",
    powershell: "run_command",
    bash: "run_command",
    run_python: "run_python",
    python: "run_python",
    py: "run_python",
    exec_python: "run_python",
    start_task: "start_task",
    start_bg: "start_task",
    run_background: "start_task",
    list_tasks: "list_tasks",
    bg_tasks: "list_tasks",
    task_logs: "task_logs",
    task_status: "task_logs",
    task_output: "task_logs",
    task_input: "task_input",
    send_input: "task_input",
    task_kill: "task_kill",
    kill_task: "task_kill",
    stop_task: "task_kill",
    web_fetch: "web_fetch",
    fetch_url: "web_fetch",
    download_file: "web_fetch",
    http_get: "web_fetch",
    clipboard: "clipboard",
    open_path: "open_path",
    open_file: "open_path",
    open: "open_path",
    system_info: "system_info",
    sysinfo: "system_info",
    screenshot: "screenshot",
    capture_screen: "screenshot",
    ocr_image: "ocr_image",
    ocr: "ocr_image",
    read_screen: "ocr_image",
    mcp_list: "mcp_list",
    mcp_call: "mcp_call",
  };

  function normalizeToolName(rawName) {
    const key = String(rawName || "").trim().toLowerCase();
    return TOOL_ALIASES[key] || null;
  }

  function normalizeArgsObject(tool, rawArgs) {
    const out = {};
    if (!rawArgs || typeof rawArgs !== "object") return out;
    for (const [canonical, aliases] of Object.entries(FIELD_ALIASES)) {
      if (canonical === "mcp_tool" && tool !== "mcp_call") continue;
      for (const a of aliases) {
        if (rawArgs[a] !== undefined && out[canonical] === undefined) {
          out[canonical] = rawArgs[a];
          break;
        }
      }
    }
    if (tool === "mcp_call" && out.mcp_tool && !out.tool) {
      out.tool = out.mcp_tool;
    }
    if (tool === "move_or_copy" && !out.mode) {
      out.mode = "move";
    }
    return out;
  }

  function getRiskLevel(toolName) {
    if (READ_TOOLS.has(toolName)) return "read";
    if (WRITE_TOOLS.has(toolName)) return "write";
    if (EXEC_TOOLS.has(toolName)) return "exec";
    return "unknown";
  }

  function stripSingleEdgeNewlines(str) {
    let s = str.replace(/\r\n/g, "\n");
    const cdataMatch = s.match(/^\s*<!\[CDATA\[([\s\S]*)\]\]>\s*$/);
    if (cdataMatch) {
      s = cdataMatch[1];
    }
    if (s.startsWith("\n")) s = s.slice(1);
    if (s.endsWith("\n")) s = s.slice(0, -1);
    return s;
  }

  function extractTagValue(inner, tagName, isBody) {
    const openRe = new RegExp(`<${tagName}\\s*>`, "i");
    const openMatch = openRe.exec(inner);
    if (!openMatch) return { found: false, value: "", rest: inner };

    const contentStart = openMatch.index + openMatch[0].length;
    const closeToken = `</${tagName}>`;
    const lowerInner = inner.toLowerCase();

    const useLast =
      tagName === "content" ||
      tagName === "code" ||
      tagName === "patch" ||
      tagName === "diff" ||
      tagName === "body" ||
      tagName === "script";
    const closeIdx = useLast
      ? lowerInner.lastIndexOf(closeToken)
      : lowerInner.indexOf(closeToken, contentStart);

    if (closeIdx === -1 || closeIdx < contentStart) {
      return { found: false, value: "", rest: inner };
    }

    const rawVal = inner.slice(contentStart, closeIdx);
    const value = isBody ? stripSingleEdgeNewlines(rawVal) : rawVal.trim();
    const rest = inner.slice(0, openMatch.index) + inner.slice(closeIdx + closeToken.length);
    return { found: true, value, rest };
  }

  function parseSingleXmlTool(rawName, innerBody) {
    const rawKey = String(rawName || "").trim().toLowerCase();
    const tool = normalizeToolName(rawKey);
    if (!tool) return null;

    const args = {};
    let remaining = innerBody;

    if (rawKey === "copy_file" || rawKey === "cp") {
      args.mode = "copy";
    }

    const bodyFieldsForTool = BODY_FIELD_ORDER.filter((field) => {
      if (field === "patch" && tool !== "apply_patch") return false;
      if (field === "code" && tool !== "run_python") return false;
      if (field === "body" && tool !== "web_fetch") return false;
      if (field === "text" && tool !== "clipboard" && tool !== "task_input") return false;
      if (field === "arguments" && tool !== "mcp_call") return false;
      return true;
    });

    for (const canonical of bodyFieldsForTool) {
      const aliases = FIELD_ALIASES[canonical] || [canonical];
      for (const tag of aliases) {
        const res = extractTagValue(remaining, tag, true);
        if (res.found) {
          args[canonical] = res.value;
          remaining = res.rest;
          break;
        }
      }
    }

    for (const canonical of SCALAR_FIELDS) {
      if (canonical === "target" && tool !== "open_path") continue;
      if (canonical === "save_to" && tool !== "web_fetch" && tool !== "screenshot") continue;
      if (canonical === "mcp_tool" && tool !== "mcp_call") continue;
      if (canonical === "server" && tool !== "mcp_call" && tool !== "mcp_list") continue;
      const aliases = FIELD_ALIASES[canonical] || [canonical];
      for (const tag of aliases) {
        const res = extractTagValue(remaining, tag, false);
        if (res.found) {
          args[canonical] = res.value;
          remaining = res.rest;
          break;
        }
      }
    }

    if (tool === "mcp_call" && args.mcp_tool) {
      args.tool = args.mcp_tool;
    }

    return { tool, args, risk: getRiskLevel(tool) };
  }

  function tryParseJsonFallback(rawText) {
    const trimmed = rawText.trim();
    if (!(trimmed.startsWith("{") || trimmed.startsWith("["))) return [];
    try {
      const parsed = JSON.parse(trimmed);
      const list = Array.isArray(parsed) ? parsed : [parsed];
      const out = [];
      for (const item of list) {
        if (!item || typeof item !== "object") continue;
        const rawKey = String(item.tool || item.name || "").trim().toLowerCase();
        const tool = normalizeToolName(rawKey);
        if (!tool) continue;
        const rawArgs = item.args && typeof item.args === "object" ? { ...item.args } : { ...item };
        delete rawArgs.tool;
        delete rawArgs.name;
        const normalized = normalizeArgsObject(tool, rawArgs);
        if (rawKey === "copy_file" || rawKey === "cp") normalized.mode = "copy";
        out.push({ tool, args: normalized, risk: getRiskLevel(tool) });
      }
      return out;
    } catch (_) {
      return [];
    }
  }

  function parseToolBlock(rawText, options) {
    const opts = options || {};
    const text = String(rawText || "");
    if (!text.trim()) return [];

    if (
      text.includes("[LOCAL_AGENT_RESULT]") ||
      text.includes("WLA_PROMPT_EXAMPLE") ||
      /example\s*=\s*["']true["']/i.test(text) ||
      /^File:\s+.+\(showing lines \d+-\d+ of \d+/m.test(text)
    ) {
      return [];
    }

    const calls = [];
    const toolOpenRe = /<tool\s+[^>]*name\s*=\s*["']([a-z0-9_]+)["'][^>]*>/gi;
    let cursor = 0;

    while (cursor < text.length) {
      toolOpenRe.lastIndex = cursor;
      const openMatch = toolOpenRe.exec(text);
      if (!openMatch) break;

      const fullOpenTag = openMatch[0];
      const toolName = openMatch[1];
      const bodyStart = openMatch.index + fullOpenTag.length;

      const nextOpenRe = /<tool\s+[^>]*name\s*=\s*["'][a-z0-9_]+["'][^>]*>/gi;
      nextOpenRe.lastIndex = bodyStart;
      const nextOpen = nextOpenRe.exec(text);

      const searchEnd = nextOpen ? nextOpen.index : text.length;
      const slice = text.slice(bodyStart, searchEnd);
      const closeRel = slice.toLowerCase().lastIndexOf("</tool>");
      if (closeRel === -1) {
        return [];
      }

      const innerBody = slice.slice(0, closeRel);
      const parsed = parseSingleXmlTool(toolName, innerBody);
      if (parsed) {
        calls.push(parsed);
      }
      cursor = bodyStart + closeRel + "</tool>".length;
    }

    if (calls.length > 0) {
      return calls;
    }

    if (opts.isAgentFence || opts.allowJsonFallback) {
      return tryParseJsonFallback(text);
    }

    return [];
  }

  function summarizeCall(call) {
    const a = call.args || {};
    switch (call.tool) {
      case "list_dir":
        return `${a.path || "."} (depth=${a.depth || 3})`;
      case "read_file":
        return `${a.path || "?"}${a.start_line || a.end_line ? ` [${a.start_line || 1}-${a.end_line || ""}]` : " (整文件)"}`;
      case "read_document":
        return `${a.path || "?"}${a.page_start ? ` (p.${a.page_start}-${a.page_end || ""})` : ""}`;
      case "code_outline":
        return `${a.path || "."}`;
      case "project_context":
        return `${a.path || "."}`;
      case "write_file":
        return `${a.path || "?"} (${String(a.content || "").split("\n").length} 行)`;
      case "edit_file":
      case "delete_file":
        return `${a.path || "?"}`;
      case "apply_patch":
        return `多文件补丁 (${String(a.patch || "").split("\n").length} 行)`;
      case "move_or_copy":
        return `[${a.mode || "move"}] ${a.src || "?"} -> ${a.dst || "?"}`;
      case "search_files":
        return `pattern="${a.pattern || ""}" in ${a.path || "."}`;
      case "grep_text":
        return `"${a.query || ""}" in ${a.path || "."}`;
      case "run_command":
        return String(a.command || "").slice(0, 95);
      case "run_python":
        return `${String(a.code || "").split("\n").length} 行 Python 脚本`;
      case "start_task":
        return `[后台] ${String(a.command || "").slice(0, 80)}`;
      case "list_tasks":
        return "查看后台任务列表";
      case "task_logs":
        return `${a.task_id || "?"} (tail=${a.tail || 100})`;
      case "task_input":
        return `${a.task_id || "?"} <- ${String(a.text || "").slice(0, 40)}`;
      case "task_kill":
        return `强杀 ${a.task_id || "?"}`;
      case "web_fetch":
        return `${a.method || "GET"} ${a.url || "?"}${a.save_to ? ` -> ${a.save_to}` : ""}`;
      case "clipboard":
        return a.action === "set" ? `写入剪贴板 (${String(a.text || "").length} 字)` : "读取剪贴板";
      case "open_path":
        return `${a.reveal ? "定位 " : "打开 "}${a.target || a.path || "?"}`;
      case "system_info":
        return `scope=${a.scope || "summary"}`;
      case "screenshot":
        return `保存至 ${a.save_to || a.path || "screenshots/auto.png"}`;
      case "ocr_image":
        return a.path ? `OCR ${a.path}` : "实时截屏 OCR";
      case "mcp_list":
        return a.server ? `列出 ${a.server} 工具` : "列出全部 MCP Server";
      case "mcp_call":
        return `${a.server || "?"}.${a.tool || a.mcp_tool || "?"}`;
      default:
        return JSON.stringify(a).slice(0, 80);
    }
  }

  const MAX_TOTAL_FEEDBACK_CHARS = 48000;

  function detectTruncatedToolBlock(rawText) {
    const text = String(rawText || "");
    if (
      !text.trim() ||
      text.includes("[LOCAL_AGENT_RESULT]") ||
      text.includes("WLA_PROMPT_EXAMPLE") ||
      /example\s*=\s*["']true["']/i.test(text) ||
      /^File:\s+.+\(showing lines \d+-\d+ of \d+/m.test(text)
    ) {
      return null;
    }
    const openRe = /<tool\s+[^>]*name\s*=\s*["']([a-z0-9_]+)["'][^>]*>/gi;
    let lastOpen = null;
    let m;
    while ((m = openRe.exec(text)) !== null) {
      lastOpen = { index: m.index, end: m.index + m[0].length, tool: normalizeToolName(m[1]) || m[1] };
    }
    if (!lastOpen) return null;
    const afterLast = text.slice(lastOpen.end).toLowerCase();
    if (!afterLast.includes("</tool>")) {
      return { truncated: true, tool: lastOpen.tool };
    }
    return null;
  }

  function formatResultsForChat(calls, results) {
    const lines = ["[LOCAL_AGENT_RESULT]"];
    const perCap = Math.max(6000, Math.floor((MAX_TOTAL_FEEDBACK_CHARS - 2500) / Math.max(1, results.length)));

    results.forEach((res, idx) => {
      const call = calls[idx] || {};
      const status = res.ok ? `OK, ${res.elapsed_ms ?? 0}ms` : "ERROR";
      const summary = summarizeCall(call);
      lines.push(`### ${idx + 1}. ${res.tool || call.tool} (${status}) — ${summary}`);
      let body = res.ok ? String(res.output ?? "") : `Error: ${res.error || "Unknown error"}`;
      if (body.length > perCap) {
        const h = Math.floor(perCap * 0.6);
        const t = Math.max(500, perCap - h - 120);
        body =
          body.slice(0, h) +
          `\n\n... [已按总预算折叠中间 ${body.length - h - t} 字符以防网页卡顿] ...\n\n` +
          body.slice(-t);
      }
      const fence = body.includes("```") ? "````" : "```";
      lines.push(`${fence}text`);
      lines.push(body);
      lines.push(fence);
    });
    lines.push(
      "请基于以上本地工具返回结果继续。若需继续操作请合并在末尾输出 `agent-tool` 代码块；若任务已完成且 Auto-Lint/测试通过，请直接总结最终结果（不要再输出工具块）。"
    );
    return lines.join("\n");
  }

  return {
    ALL_TOOLS,
    READ_TOOLS,
    WRITE_TOOLS,
    EXEC_TOOLS,
    getRiskLevel,
    parseToolBlock,
    detectTruncatedToolBlock,
    summarizeCall,
    formatResultsForChat,
  };
});
