/* 视萃插件后台：代理对本地服务的请求，避开页面 CSP 限制。 */

const DEFAULT_BASE = "http://127.0.0.1:8080";

async function getBase() {
  try {
    const stored = await chrome.storage.local.get("shicuiBase");
    return (stored.shicuiBase || DEFAULT_BASE).replace(/\/+$/, "");
  } catch (error) {
    return DEFAULT_BASE;
  }
}

async function callApi(path, options = {}) {
  const base = await getBase();
  const response = await fetch(base + path, {
    method: options.method || "GET",
    headers: options.body ? { "Content-Type": "application/json" } : undefined,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  const text = await response.text();
  let payload = null;
  try { payload = text ? JSON.parse(text) : null; } catch (error) { payload = { raw: text }; }
  if (!response.ok) {
    const detail = payload && payload.detail;
    const message = typeof detail === "string"
      ? detail
      : (detail && (detail.hint || detail.error)) || `请求失败（${response.status}）`;
    throw new Error(message);
  }
  return payload;
}

async function downloadPackage(reportId, filename) {
  const base = await getBase();
  const url = `${base}/api/v1/reports/${encodeURIComponent(reportId)}/package`;
  await chrome.downloads.download({ url, filename, saveAs: false });
  return { ok: true };
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || !message.type) return false;
  if (message.type === "shicui:api") {
    callApi(message.path, message.options || {})
      .then((data) => sendResponse({ ok: true, data }))
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }
  if (message.type === "shicui:download") {
    downloadPackage(message.reportId, message.filename)
      .then((data) => sendResponse(data))
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }
  if (message.type === "shicui:ping") {
    getBase()
      .then((base) => fetch(`${base}/api/v1/health`))
      .then((r) => r.json())
      .then((data) => sendResponse({ ok: true, data }))
      .catch((error) => sendResponse({ ok: false, error: error.message }));
    return true;
  }
  return false;
});

chrome.runtime.onInstalled.addListener(async () => {
  const stored = await chrome.storage.local.get("shicuiBase");
  if (!stored.shicuiBase) await chrome.storage.local.set({ shicuiBase: DEFAULT_BASE });
});
