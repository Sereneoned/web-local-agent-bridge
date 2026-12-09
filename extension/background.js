/**
 * Background Service Worker for Web Local Agent Bridge.
 * Proxies HTTP requests to http://127.0.0.1:<port> so page CSP / mixed-content
 * restrictions on any web AI chat never block communication with the local bridge.
 */

const ALLOWED_BRIDGE_HOST_RE = /^http:\/\/(127\.0\.0\.1|localhost)(:\d{1,5})?$/i;

chrome.action.onClicked.addListener(async (tab) => {
  if (!tab || !tab.id) return;
  try {
    await chrome.tabs.sendMessage(tab.id, { type: "WLA_TOGGLE_PANEL" });
  } catch (_) {
    try {
      await chrome.tabs.reload(tab.id);
    } catch (_) {}
  }
});

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || message.type !== "WLA_BRIDGE_REQUEST") {
    return false;
  }

  handleBridgeRequest(message)
    .then(sendResponse)
    .catch((err) => {
      sendResponse({
        ok: false,
        status: 0,
        error: err instanceof Error ? err.message : String(err),
      });
    });

  return true;
});

async function handleBridgeRequest(msg) {
  const baseUrl = String(msg.bridgeUrl || "http://127.0.0.1:18765").replace(/\/+$/, "");
  if (!ALLOWED_BRIDGE_HOST_RE.test(baseUrl)) {
    return {
      ok: false,
      status: 0,
      error: `安全拦截：Bridge 地址必须为 http://127.0.0.1:<port> 或 http://localhost:<port>（当前：${baseUrl}）`,
    };
  }

  const endpoint = String(msg.endpoint || "/health");
  const method = (msg.method || "GET").toUpperCase();
  const token = String(msg.token || "").trim();
  const timeoutMs = Number(msg.timeoutMs || (endpoint === "/tool" || endpoint === "/batch" ? 620000 : 8000));

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  const headers = {
    "Content-Type": "application/json",
  };
  if (token) {
    headers["X-Local-Agent-Token"] = token;
  }

  const fetchOpts = {
    method,
    headers,
    signal: controller.signal,
  };
  if (method !== "GET" && method !== "HEAD" && msg.body !== undefined) {
    fetchOpts.body = JSON.stringify(msg.body);
  }

  try {
    const resp = await fetch(`${baseUrl}${endpoint}`, fetchOpts);
    const rawText = await resp.text();
    let data = null;
    try {
      data = rawText ? JSON.parse(rawText) : null;
    } catch (_) {
      data = { raw: rawText };
    }
    return {
      ok: resp.ok && (!data || data.ok !== false),
      status: resp.status,
      data,
      error: !resp.ok ? (data && data.error) || `HTTP ${resp.status}` : (data && data.error) || null,
    };
  } catch (err) {
    if (err && err.name === "AbortError") {
      return { ok: false, status: 0, error: `请求超时（>${Math.round(timeoutMs / 1000)}s）` };
    }
    return {
      ok: false,
      status: 0,
      error: `无法连接本地 Bridge（${baseUrl}），请确认 start_bridge.bat / server.py 已启动。`,
    };
  } finally {
    clearTimeout(timer);
  }
}
