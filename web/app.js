"use strict";

window.hydrateIcons?.();

const $ = (id) => document.getElementById(id);
const state = {jobs: [], reports: [], groups: [], deletingReports: false, activeGroup: "", exportingSkill: false, summarizingGroup: false, topicSummary: null, downloading: false, auth: null, page: "import", reportFrom: "library", loading: true, refreshing: false, selectedReports: new Set(), queueOpen: false};
const statuses = {queued: "等待处理", running: "处理中", pausing: "正在暂停", paused: "已暂停", cancelling: "正在取消", succeeded: "报告已生成", failed: "处理失败", cancelled: "已取消"};
const phases = {queued: "等待处理", starting: "准备处理", parse: "解析链接", crawl: "获取视频", metadata: "读取视频信息", audio: "提取音频", transcribe: "转写音频", analyze: "分析视频内容", render: "生成报告", done: "已完成", completed: "已完成"};
const platforms = {dy: "抖音", douyin: "抖音", bili: "哔哩哔哩", bilibili: "哔哩哔哩", xhs: "小红书", xiaohongshu: "小红书"};
const active = (job) => ["queued", "running", "pausing", "cancelling"].includes(job.status);
const escape = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[char]));
const date = (value) => value ? new Date(value).toLocaleString("zh-CN", {month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit"}) : "";
const reportUrl = (id, action) => `/api/v1/reports/${encodeURIComponent(id)}/${action}`;

async function api(path, options = {}) {
  const response = await fetch(`/api/v1${path}`, {headers: {"Content-Type": "application/json"}, ...options});
  const body = await response.json();
  if (!response.ok) {
    const detail = body.detail;
    const message = typeof detail === "string" ? detail : detail?.rejected?.map((item) => item.error).join("；");
    throw new Error(message || "请求未完成，请稍后重试。");
  }
  return body;
}

function notice(id, message, error = false) {
  const element = $(id);
  element.textContent = message;
  element.classList.toggle("error", error);
  element.hidden = !message;
}

function videoTitle(value) {
  const text = String(value || "").trim();
  const urlIndex = text.search(/https?:\/\//i);
  let beforeUrl = urlIndex >= 0 ? text.slice(0, urlIndex) : text;
  beforeUrl = beforeUrl.replace(/^\s*\d+(?:\.\d+)?\s*复制打开抖音[，,]?\s*/i, "");
  const marker = beforeUrl.lastIndexOf("的作品");
  let title = marker >= 0 ? beforeUrl.slice(marker + 3) : beforeUrl;
  title = title.replace(/^[】\]]\s*/, "").replace(/看看[】\]]?\s*$/, "")
    .replace(/#[^#\s]+/g, "").replace(/【[^】]*】\s*$/, "").trim();
  return title || "视频链接待解析";
}

function failureMessage(job) {
  if (/自动重试中/.test(job.error || "")) return job.error;
  const retryPrefix = Number(job.retry_count) > 0 ? `已自动重试 ${job.retry_count} 次：` : "";
  if (/cookie|登录|login|验证码|captcha/i.test(job.error || "")) return "视频读取需要重新验证抖音登录，请连接抖音后重试。";
  const messages = {
    crawl: "暂时未能读取视频，请检查链接及登录状态后重试。",
    metadata: "视频信息读取失败，请稍后重试。",
    audio: "音频提取未完成，请重新处理。",
    transcribe: "语音转写服务连接中断，请重试。",
    analyze: "内容分析服务暂时未响应，请重试。",
    render: "报告生成未完成，请重试。"
  };
  return retryPrefix + (messages[job.phase] || "本次处理未完成，请重新处理。");
}

function reportRows(reports, emptyText, selectable = true) {
  if (!reports.length) return `<p class="empty">${escape(emptyText)}${state.reports.length ? "" : ' <a href="#import">导入视频 →</a>'}</p>`;
  return reports.map((report) => `<article class="report-row${selectable ? "" : " report-row-compact"}${selectable && state.selectedReports.has(report.id) ? " is-selected" : ""}">${selectable ? `<label class="report-select"><input type="checkbox" data-report-id="${escape(report.id)}" ${state.selectedReports.has(report.id) ? "checked" : ""}><span class="sr-only">选择报告</span></label>` : ""}<a class="report-cover" href="#report/${encodeURIComponent(report.id)}" tabindex="-1" aria-hidden="true"><img src="${reportUrl(report.id, "cover")}" alt="" loading="lazy" onerror="this.remove()"><span class="report-cover-fallback">视频</span></a><div class="row-main"><a class="row-title" href="#report/${encodeURIComponent(report.id)}">${escape(videoTitle(report.title || "未命名视频报告"))}</a><div class="row-meta">${[report.author, platforms[report.platform] || "视频", state.groups.find((group) => group.id === report.group_id)?.name || "未分组", date(report.created_at)].filter(Boolean).map((value) => `<span>${escape(value)}</span>`).join("")}</div></div><div class="row-actions"><a href="#report/${encodeURIComponent(report.id)}">阅读报告</a><a href="${reportUrl(report.id, "download")}" download>下载</a>${selectable ? `<button class="report-delete-button" data-delete-report="${escape(report.id)}" aria-label="删除报告：${escape(videoTitle(report.title))}">删除</button>` : ""}</div></article>`).join("");
}

function filteredReports() {
  const query = $("report-search").value.trim().toLocaleLowerCase();
  const group = state.activeGroup;
  return state.reports.filter((report) => (!group || (group === "ungrouped" ? !report.group_id : report.group_id === group)) && [report.title, report.author, report.category, state.groups.find((item) => item.id === report.group_id)?.name].some((value) => String(value || "").toLocaleLowerCase().includes(query)));
}

function renderGroupOptions() {
  if (state.activeGroup && state.activeGroup !== "ungrouped" && !state.groups.some((group) => group.id === state.activeGroup)) state.activeGroup = "";
  const groups = [{id: "", name: "全部报告", report_count: state.reports.length}, {id: "ungrouped", name: "未分组", report_count: state.reports.filter((report) => !report.group_id).length}, ...state.groups];
  const focusedGroup = document.activeElement?.dataset?.filterGroup;
  $("group-filter").innerHTML = groups.map((group) => `<button type="button" class="group-filter-item" data-filter-group="${escape(group.id)}" aria-pressed="${state.activeGroup === group.id}"><span class="group-filter-name">${escape(group.name)}</span><span class="group-filter-count">${group.report_count}</span></button>`).join("");
  if (focusedGroup !== undefined) Array.from($("group-filter").querySelectorAll("button")).find((button) => button.dataset.filterGroup === focusedGroup)?.focus();
  const value = $("move-group").value;
  $("move-group").innerHTML = '<option value="">移至未分组</option>' + state.groups.map((group) => `<option value="${escape(group.id)}">${escape(group.name)}</option>`).join("");
  if (Array.from($("move-group").options).some((option) => option.value === value)) $("move-group").value = value;
}

function renderReports() {
  const query = $("report-search").value.trim().toLocaleLowerCase();
  const reports = filteredReports();
  state.selectedReports.forEach((id) => {if (!state.reports.some((report) => report.id === id)) state.selectedReports.delete(id);});
  $("library-summary").textContent = query || state.activeGroup ? `找到 ${reports.length} 份报告` : `已保存 ${state.reports.length} 份视频报告`;
  const groupName = state.groups.find((group) => group.id === state.activeGroup)?.name || (state.activeGroup === "ungrouped" ? "未分组" : "全部报告");
  $("current-group-name").textContent = groupName;
  $("current-group-count").textContent = `${reports.length} 份`;
  $("library-reports").innerHTML = reportRows(reports, query ? "没有匹配的报告，请尝试其他关键词。" : state.activeGroup ? "此分组暂无报告。" : "知识库还没有报告。");
  $("group-filter").querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.filterGroup === state.activeGroup)));
  $("selection-actions").hidden = state.selectedReports.size === 0;
  $("library-selection-bar").classList.toggle("has-selection", state.selectedReports.size > 0);
  $("recent-reports").innerHTML = reportRows(state.reports.slice(0, 3), "还没有生成报告。", false);
  $("selected-reports-count").textContent = `已选 ${state.selectedReports.size} 份`;
  $("batch-download").disabled = state.downloading || state.selectedReports.size === 0;
  $("export-group-skill").hidden = !state.groups.some((group) => group.id === state.activeGroup);
  $("export-group-skill").disabled = state.exportingSkill || !state.groups.some((group) => group.id === state.activeGroup && group.report_count > 0);
  $("generate-group-summary").hidden = !state.groups.some((group) => group.id === state.activeGroup);
  $("generate-group-summary").disabled = state.summarizingGroup || !state.groups.some((group) => group.id === state.activeGroup && group.report_count >= 2);
  renderTopicSummary();
  $("move-reports").disabled = state.selectedReports.size === 0;
  $("clear-selection").disabled = state.selectedReports.size === 0;
  $("batch-delete-reports").disabled = state.deletingReports || state.selectedReports.size === 0;
  const visibleIds = reports.map((report) => report.id);
  $("select-all-reports").checked = visibleIds.length > 0 && visibleIds.every((id) => state.selectedReports.has(id));
  $("select-all-reports").indeterminate = visibleIds.some((id) => state.selectedReports.has(id)) && !$("select-all-reports").checked;
}

function coverUrl(job) {
  const report = state.reports.find((item) => item.job_id === job.id);
  return report ? `/api/v1/reports/${encodeURIComponent(report.id)}/cover` : (job.cover_url || job.cover || "");
}

function renderJobs() {
  const count = state.jobs.filter(active).length;
  $("queue-summary").textContent = count ? `${count} 个任务进行中` : `${state.jobs.filter((job) => job.status === "succeeded").length} 份报告已生成`;
  const rows = state.jobs.length ? state.jobs.map((job) => {
    const report = state.reports.find((item) => item.job_id === job.id);
    const title = videoTitle(report?.title || job.source_text || job.source_url);
    const progress = Math.max(0, Math.min(100, Number(job.progress) || 0));
    const status = statuses[job.status] || "状态待确认";
    let actions = "";
    if (report) actions += `<a href="#report/${encodeURIComponent(report.id)}">阅读报告</a>`;
    if (["failed", "cancelled"].includes(job.status)) actions += `<button class="text-button" data-job="${escape(job.id)}" data-action="retry">重新处理</button>`;
    if (["queued", "running"].includes(job.status)) actions += `<button class="text-button" data-job="${escape(job.id)}" data-action="pause">暂停</button>`;
    if (job.status === "paused") actions += `<button class="text-button" data-job="${escape(job.id)}" data-action="resume">继续</button>`;
    if (!["succeeded", "deleted"].includes(job.status)) actions += `<button class="text-button danger-button" data-job="${escape(job.id)}" data-action="delete">删除</button>`;
    const cover = coverUrl(job);
    return `<article class="job-row" data-job-id="${escape(job.id)}" data-status="${escape(job.status)}"><div class="job-cover">${cover ? `<img src="${escape(cover)}" alt="">` : `<span aria-hidden="true">视频</span>`}</div><div class="row-main"><p class="job-title">${escape(title)}</p><div class="row-meta"><span>${escape(platforms[job.platform] || "视频")}</span><span>${escape(date(job.created_at))}</span></div>${active(job) ? `<progress class="job-progress" max="100" value="${progress}" aria-label="任务阶段进度"></progress>` : ""}${job.error && job.status === "failed" ? `<p class="job-error">${escape(failureMessage(job))}</p><details class="error-details"><summary>技术详情</summary><pre>${escape(job.error)}</pre></details>` : ""}</div><div class="job-state"><span class="job-status"><span class="status-glyph" aria-hidden="true">${job.status === "succeeded" ? "✓" : job.status === "failed" ? "!" : "•"}</span>${status}</span>${job.status === "running" ? `<span class="job-phase">${escape(phases[job.phase] || "处理视频")}</span>` : ""}${actions ? `<div class="row-actions">${actions}</div>` : ""}</div></article>`;
  }).join("") : '<p class="empty">还没有处理任务。<a href="#import">导入视频 →</a></p>';
  $("queue-list").innerHTML = rows;
}

function showQueue(open = true) {
  state.queueOpen = open;
  setQueueMode(open ? "preview" : "minimized");
}

function notifyJob(job) {
  if (!["succeeded", "failed"].includes(job.status)) return;
  showQueue(true);
  const summary = job.status === "succeeded" ? "报告已生成，可以开始阅读。" : failureMessage(job);
  notice("job-feedback", summary, job.status === "failed");
}

function renderAuth() {
  const auth = state.auth;
  if (!auth) return;
  const connectedLabel = auth.state === "success" ? "抖音已连接" : "已有登录信息";
  const waiting = ["starting", "waiting_qr"].includes(auth.state);
  const stateLabels = {idle: auth.logged_in ? "已有登录信息" : "未连接", starting: "正在启动", waiting_qr: "等待扫码", success: "已连接", expired: "二维码已过期", error: "连接失败", cancelled: "已取消"};
  const stateMark = $("account-state-mark");
  $("account-state-label").textContent = stateLabels[auth.state] || "连接状态";
  $("account-message").textContent = auth.logged_in ? (auth.state === "success" ? "登录状态有效，可以开始分析抖音视频。" : "检测到本机登录信息，读取视频时会自动验证。") : auth.message || "尚未连接抖音";
  stateMark.className = `account-state-mark state-${auth.state || "idle"}`;
  $("account-label").textContent = auth.logged_in ? connectedLabel : "连接抖音";
  $("account-dot").classList.toggle("connected", auth.logged_in);
  $("login-start").hidden = auth.logged_in;
  $("login-start").disabled = waiting;
  $("login-start").textContent = waiting ? "等待扫码…" : ["expired", "error"].includes(auth.state) ? "重新扫码连接" : "扫码连接";
  $("login-logout").hidden = !(auth.logged_in || waiting);
  $("login-logout").textContent = waiting && !auth.logged_in ? "取消连接" : "退出登录";
  const showQr = auth.qr_available && waiting && !auth.logged_in;
  $("login-qr").hidden = !showQr;
  $("qr-hint").hidden = !showQr;
  if (showQr && $("login-qr").dataset.session !== auth.session_id) {
    $("login-qr").dataset.session = auth.session_id;
    $("login-qr").src = `/api/v1/auth/douyin/qr?session=${encodeURIComponent(auth.session_id || "")}&t=${Date.now()}`;
  }
  if (!showQr) delete $("login-qr").dataset.session;
}

async function refresh() {
  if (state.refreshing) return;
  state.refreshing = true;
  const previousJobs = state.jobs;
  const oldJobs = JSON.stringify(state.jobs);
  const oldReports = JSON.stringify([state.reports, state.groups]);
  const results = await Promise.allSettled([api("/jobs?limit=500"), api("/reports?limit=500"), api("/auth/douyin/status")]);
  if (results[0].status === "fulfilled") state.jobs = results[0].value.jobs;
  if (results[1].status === "fulfilled") {state.reports = results[1].value.reports; state.groups = results[1].value.groups || [];}
  if (results[2].status === "fulfilled") state.auth = results[2].value;
  const previousById = new Map(previousJobs.map((job) => [job.id, job]));
  state.jobs.forEach((job) => {
    const previous = previousById.get(job.id);
    if (previous && previous.status !== job.status && ["succeeded", "failed"].includes(job.status)) notifyJob(job);
  });
  const failed = results.some((result) => result.status === "rejected");
  notice("service-error", failed ? "部分数据暂时无法读取，请检查服务连接。页面会自动重试。" : "", true);
  const reportsChanged = JSON.stringify([state.reports, state.groups]) !== oldReports;
  if (state.loading || reportsChanged || JSON.stringify(state.jobs) !== oldJobs) {
    const focused = document.activeElement;
    const jobId = focused?.dataset?.job;
    const action = focused?.dataset?.action;
    const openDetails = new Set(Array.from($("queue-list").querySelectorAll("details[open]")).map((details) => details.closest(".job-row").dataset.jobId));
    const focusedSummaryJob = focused?.matches(".error-details summary") ? focused.closest(".job-row").dataset.jobId : null;
    renderJobs();
    for (const row of $("queue-list").querySelectorAll(".job-row")) {
      const details = row.querySelector(".error-details");
      if (details && openDetails.has(row.dataset.jobId)) details.open = true;
      if (details && row.dataset.jobId === focusedSummaryJob) details.querySelector("summary").focus();
    }
    if (jobId) Array.from($("queue-list").querySelectorAll("button[data-job]")).find((button) => button.dataset.job === jobId && button.dataset.action === action)?.focus();
  }
  if (state.loading || reportsChanged) {renderGroupOptions(); renderReports();}
  renderAuth();
  state.loading = false;
  state.refreshing = false;
}

async function route() {
  const hash = location.hash.slice(1);
  const match = hash.match(/^report\/([^/]+)$/);
  const requestedPage = match ? "report" : ["import", "jobs", "library"].includes(hash) ? hash : "import";
  const page = requestedPage === "jobs" ? "import" : requestedPage;
  if (state.page !== "report" && page === "report") state.reportFrom = state.page === "jobs" ? "jobs" : "library";
  state.page = page;
  for (const name of ["import", "library", "report"]) $("page-" + name).hidden = name !== page;
  if (requestedPage === "jobs") showQueue(true);
  const navPage = requestedPage === "jobs" ? "jobs" : page === "report" ? "library" : page;
  document.querySelectorAll("nav [data-page]").forEach((link) => {
    if (link.dataset.page === navPage) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  if (match) {
    const id = decodeURIComponent(match[1]);
    document.querySelector(".export-menu")?.removeAttribute("open");
    notice("report-loading", "正在打开报告…");
    $("report-back").href = `#${state.reportFrom}`;
    $("report-back").textContent = state.reportFrom === "jobs" ? "← 返回处理任务" : "← 返回知识库";
    $("report-frame").removeAttribute("src");
    notice("report-error", "");
    try {
      await api(`/reports/${encodeURIComponent(id)}`);
      if (location.hash.slice(1) === hash) $("report-frame").src = reportUrl(id, "view") + "?embedded=1&v=" + Date.now();
    } catch (error) {if (location.hash.slice(1) === hash) {notice("report-loading", ""); notice("report-error", error.message, true);}}
  } else $("report-frame").removeAttribute("src");
  window.scrollTo(0, 0);
  document.title = `${{import: "导入视频", jobs: "处理任务", library: "知识库", report: "视频报告"}[page]} · 视萃`;
}

$("import-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = $("video-input").value.trim();
  if (!text) {notice("import-feedback", "请先粘贴视频链接或分享文本。", true); $("video-input").focus(); return;}
  $("import-submit").disabled = true;
  $("import-submit").textContent = "正在提交…";
  showGoal(!$("goal-field").hidden && Boolean($("analysis-goal").value.trim()));
  notice("import-feedback", "");
  try {
    const result = await api("/jobs", {method: "POST", body: JSON.stringify({text, analysis_goal: $("analysis-goal").value.trim()})});
    const rejected = result.rejected || [];
    if (rejected.length) {
      // Keep rejected inputs editable while accepted videos enter the queue.
      $("video-input").value = rejected.map((item) => item.input).join("\n");
      notice("import-feedback", `已提交 ${result.jobs.length} 个视频；${rejected.length} 条未提交：${rejected.map((item) => `${item.input}：${item.error}`).join("；")}`, true);
    } else {
      $("video-input").value = "";
      notice("import-feedback", `已提交 ${result.jobs.length} 个视频，可在处理任务中查看进度。`);
      showQueue(true);
    }
    updateInputCount();
    await refresh();
  } catch (error) {notice("import-feedback", error.message, true);}
  finally {$("import-submit").disabled = false; $("import-submit").innerHTML = `开始分析（${submitKey}） <span data-icon="arrowUpRight"></span>`; window.hydrateIcons?.();}
});

function updateInputCount() {
  const count = new Set($("video-input").value.split("\n").map((line) => line.trim()).filter(Boolean)).size;
  $("input-count").textContent = count ? `${count} 条输入` : "尚未输入";
}
$("video-input").addEventListener("input", updateInputCount);
const submitKey = navigator.platform.includes("Mac") ? "⌘ ↵" : "Ctrl ↵";
$("import-submit").title = `${submitKey} 快速开始分析`;
$("import-submit").setAttribute("aria-keyshortcuts", submitKey);
const goalToggle = $("goal-toggle");
const goalField = $("goal-field");
function showGoal(open) {
  goalField.hidden = !open;
  goalToggle.setAttribute("aria-expanded", String(open));
  goalToggle.textContent = $("analysis-goal").value.trim() || open ? "学习目标已设置" : "＋ 学习目标";
  goalToggle.classList.toggle("is-active", open || Boolean($("analysis-goal").value.trim()));
}
goalToggle.addEventListener("click", () => {
  showGoal(goalField.hidden);
  if (!goalField.hidden) $("analysis-goal").focus();
});
$("analysis-goal").addEventListener("input", () => showGoal(!goalField.hidden));
document.querySelectorAll("[data-prompt]").forEach((button) => button.addEventListener("click", () => {
  const input = $("video-input");
  input.value = button.dataset.prompt || "";
  updateInputCount();
  input.focus();
}));
$("report-search").addEventListener("input", () => {state.selectedReports.clear(); renderReports();});
$("queue-list").addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-job]");
  if (!button || button.disabled) return;
  const action = button.dataset.action;
  if (action === "delete") {
    pendingDelete = button.dataset.job;
    $("delete-title").textContent = button.closest(".job-row").querySelector(".job-title").textContent;
    notice("delete-error", "");
    $("delete-dialog").showModal();
    $("delete-cancel").focus();
    return;
  }
  button.disabled = true;
  notice("job-feedback", "");
  try {await api(`/jobs/${encodeURIComponent(button.dataset.job)}/${action}`, {method: "POST"}); await refresh();}
  catch (error) {notice("job-feedback", error.message, true); button.disabled = false;}
});
let pendingDelete = null;
const deleteDialog = $("delete-dialog");
$("delete-cancel").addEventListener("click", () => deleteDialog.close());
deleteDialog.addEventListener("close", () => {
  const trigger = Array.from(document.querySelectorAll('[data-action="delete"]')).find(el => el.dataset.job === pendingDelete);
  (trigger || $("account-toggle")).focus();
  pendingDelete = null;
});
$("delete-confirm").addEventListener("click", async () => {
  if (!pendingDelete) return;
  const button = $("delete-confirm");
  button.disabled = true;
  $("delete-cancel").disabled = true;
  button.textContent = "正在删除…";
  try {
    await api(`/jobs/${encodeURIComponent(pendingDelete)}`, {method: "DELETE"});
    state.jobs = state.jobs.filter(job => job.id !== pendingDelete);
    renderJobs();
    deleteDialog.close();
    notice("job-feedback", "任务已删除。");
    try { await refresh(); }
    catch (_) { notice("job-feedback", "任务已删除，但列表刷新失败，请稍后点击刷新。", true); }
  } catch (error) {notice("delete-error", error.message, true);}
  finally {
    button.disabled = false;
    $("delete-cancel").disabled = false;
    button.textContent = "删除任务";
  }
});
deleteDialog.addEventListener("cancel", event => {
  if ($("delete-confirm").disabled) event.preventDefault();
});

function setQueueMode(mode) {
  $("queue-popover").dataset.mode = mode;
  $("queue-preview").setAttribute("aria-expanded", String(mode !== "minimized"));
  $("queue-fullscreen").setAttribute("aria-label", mode === "fullscreen" ? "退出全屏处理队列" : "全屏处理队列");
  document.body.classList.toggle("queue-fullscreen", mode === "fullscreen");
}
setQueueMode("minimized");
$("queue-minimize").addEventListener("click", () => setQueueMode("minimized"));
$("queue-preview").addEventListener("click", () => setQueueMode($("queue-popover").dataset.mode === "minimized" ? "preview" : "minimized"));
$("queue-fullscreen").addEventListener("click", () => setQueueMode($("queue-popover").dataset.mode === "fullscreen" ? "preview" : "fullscreen"));
document.addEventListener("keydown", event => {if (event.key === "Escape") setQueueMode("minimized");});
$("select-all-reports").addEventListener("change", (event) => {
  filteredReports().forEach((report) => {
    if (event.target.checked) state.selectedReports.add(report.id); else state.selectedReports.delete(report.id);
  });
  renderReports();
});
$("library-reports").addEventListener("change", (event) => {
  const checkbox = event.target.closest("input[data-report-id]");
  if (!checkbox) return;
  if (checkbox.checked) state.selectedReports.add(checkbox.dataset.reportId); else state.selectedReports.delete(checkbox.dataset.reportId);
  renderReports();
});
const reportDeleteDialog = $("report-delete-dialog");
let reportsToDelete = [];
function askToDeleteReports(ids) {
  if (!ids.length || state.deletingReports) return;
  reportsToDelete = [...ids];
  $("report-delete-title").textContent = ids.length === 1 ? videoTitle(state.reports.find((report) => report.id === ids[0])?.title) : `确定删除所选的 ${ids.length} 份报告？`;
  notice("report-delete-error", "");
  reportDeleteDialog.showModal();
  $("report-delete-cancel").focus();
}
$("library-reports").addEventListener("click", (event) => {
  const button = event.target.closest("[data-delete-report]");
  if (button) askToDeleteReports([button.dataset.deleteReport]);
});
$("batch-delete-reports").addEventListener("click", () => askToDeleteReports([...state.selectedReports]));
$("report-delete-cancel").addEventListener("click", () => reportDeleteDialog.close());
reportDeleteDialog.addEventListener("cancel", (event) => {if (state.deletingReports) event.preventDefault();});
$("report-delete-confirm").addEventListener("click", async () => {
  if (state.deletingReports) return;
  state.deletingReports = true;
  const button = $("report-delete-confirm"); button.disabled = true;
  $("report-delete-cancel").disabled = true; button.textContent = "正在删除…";
  try {
    const result = await updateGroups("/reports/batch-delete", {method: "POST", body: JSON.stringify({report_ids: reportsToDelete})});
    reportsToDelete.forEach((id) => state.selectedReports.delete(id));
    renderReports(); reportDeleteDialog.close();
    notice("library-feedback", `已删除 ${result.deleted} 份报告，本地来源文件已保留。`);
  } catch (error) {notice("report-delete-error", error.message, true);}
  finally {state.deletingReports = false; button.disabled = false; $("report-delete-cancel").disabled = false; button.textContent = "删除报告"; renderReports();}
});
$("batch-download").addEventListener("click", async () => {
  if (!state.selectedReports.size) return;
  const button = $("batch-download");
  button.disabled = true;
  state.downloading = true;
  button.textContent = "正在打包…";
  try {
    const response = await fetch("/api/v1/reports/batch-download", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({report_ids: [...state.selectedReports]})});
    if (!response.ok) {const body = await response.json().catch(() => ({})); throw new Error(body.detail || "批量下载失败。");}
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a"); anchor.href = url; anchor.download = "视萃-批量报告.zip"; document.body.append(anchor); anchor.click(); anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (error) {notice("service-error", error.message, true);}
  finally {state.downloading = false; button.textContent = "批量下载"; renderReports();}
});
$("group-filter").addEventListener("click", (event) => {
  const button = event.target.closest("[data-filter-group]");
  if (!button) return;
  state.activeGroup = button.dataset.filterGroup;
  state.selectedReports.clear();
  notice("library-feedback", "");
  renderReports();
});
$("export-group-skill").addEventListener("click", async () => {
  const group = state.groups.find((item) => item.id === state.activeGroup);
  if (!group || state.exportingSkill) return;
  const button = $("export-group-skill"); state.exportingSkill = true;
  button.disabled = true; button.textContent = "正在转换…";
  notice("library-feedback", `正在转换「${group.name}」的全部 ${group.report_count} 份报告与原文稿…`);
  try {
    const response = await fetch(`/api/v1/report-groups/${encodeURIComponent(group.id)}/skill`, {method: "POST"});
    if (!response.ok) {const body = await response.json().catch(() => ({})); throw new Error(body.detail || "Skill 转换失败。");}
    const url = URL.createObjectURL(await response.blob());
    const anchor = document.createElement("a"); anchor.href = url;
    anchor.download = response.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] || "知识库-skill.zip";
    document.body.append(anchor); anchor.click(); anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    notice("library-feedback", `「${group.name}」Skill 已下载。解压后将其中的 Skill 文件夹放入 ~/.codex/skills 即可使用。`);
  } catch (error) {notice("library-feedback", error.message, true);}
  finally {state.exportingSkill = false; button.textContent = "分组转 Skill"; renderReports();}
});
$("clear-selection").addEventListener("click", () => {state.selectedReports.clear(); renderReports();});

async function updateGroups(path, options, feedback = "library-feedback") {
  const result = await api(path, options);
  const data = await api("/reports?limit=500");
  state.reports = data.reports; state.groups = data.groups;
  renderGroupOptions(); renderReports();
  notice(feedback, "操作完成。");
  return result;
}
$("auto-group").addEventListener("click", async () => {
  const button = $("auto-group"); button.disabled = true;
  try {
    const result = await updateGroups("/report-groups/auto", {method: "POST"});
    notice("library-feedback", `已按标题分类整理 ${result.grouped} 份未分组报告。`);
  } catch (error) {notice("library-feedback", error.message, true);}
  finally {button.disabled = false;}
});
$("move-reports").addEventListener("click", async () => {
  const button = $("move-reports"); button.disabled = true;
  try {
    await updateGroups("/report-groups/move", {method: "POST", body: JSON.stringify({report_ids: [...state.selectedReports], group_id: $("move-group").value || null})});
    state.selectedReports.clear();
  } catch (error) {notice("library-feedback", error.message, true);}
  finally {renderReports();}
});
function renderGroupManagement() {
  $("group-management-list").innerHTML = state.groups.map((group) => `<form class="group-management-row" data-group-id="${escape(group.id)}"><input aria-label="分组名称" name="name" value="${escape(group.name)}" required maxlength="50"><span>${group.report_count} 份报告</span><button type="submit" class="text-button">重命名</button><button type="button" class="text-button danger-button" data-delete-group="${escape(group.id)}">删除</button></form>`).join("") || '<p class="empty">暂无分组。</p>';
}
$("manage-groups").addEventListener("click", () => {renderGroupManagement(); notice("groups-feedback", ""); $("groups-dialog").showModal();});
$("groups-close").addEventListener("click", () => $("groups-dialog").close());
$("create-group-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter; button.disabled = true;
  try {await updateGroups("/report-groups", {method: "POST", body: JSON.stringify({name: $("new-group-name").value})}, "groups-feedback"); $("new-group-name").value = ""; renderGroupManagement();}
  catch (error) {notice("groups-feedback", error.message, true);}
  finally {button.disabled = false;}
});
$("group-management-list").addEventListener("submit", async (event) => {
  event.preventDefault(); const form = event.target; const button = event.submitter; button.disabled = true;
  try {await updateGroups(`/report-groups/${encodeURIComponent(form.dataset.groupId)}`, {method: "PATCH", body: JSON.stringify({name: form.elements.name.value})}, "groups-feedback"); renderGroupManagement();}
  catch (error) {notice("groups-feedback", error.message, true);}
  finally {button.disabled = false;}
});
$("group-management-list").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-delete-group]");
  if (!button || !confirm("删除此分组？组内报告将移至未分组，报告文件会保留。")) return;
  button.disabled = true;
  try {await updateGroups(`/report-groups/${encodeURIComponent(button.dataset.deleteGroup)}`, {method: "DELETE"}, "groups-feedback"); renderGroupManagement();}
  catch (error) {notice("groups-feedback", error.message, true);}
  finally {button.disabled = false;}
});

const accountDialog = $("account-panel");
const logoutDialog = $("logout-dialog");
$("account-toggle").addEventListener("click", () => {
  if (accountDialog.open) {accountDialog.close(); return;}
  accountDialog.showModal();
  $("account-toggle").setAttribute("aria-expanded", "true");
  $("account-heading").focus();
});
$("account-close").addEventListener("click", () => accountDialog.close());
accountDialog.addEventListener("click", (event) => {
  if (event.target !== accountDialog) return;
  const rect = accountDialog.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) accountDialog.close();
});
accountDialog.addEventListener("close", () => {
  $("account-toggle").setAttribute("aria-expanded", "false");
  $("account-toggle").focus();
});
for (const [id, action] of [["login-start", "start"], ["login-logout", "logout"]]) {
  $(id).addEventListener("click", async () => {
    if (action === "logout") {
      accountDialog.close();
      logoutDialog.showModal();
      $("logout-cancel").focus();
      return;
    }
    $(id).disabled = true;
    try {state.auth = await api(`/auth/douyin/${action}`, {method: "POST"}); renderAuth();}
    catch (error) {state.auth = {...(state.auth || {}), state: "error", message: error.message, logged_in: Boolean(state.auth?.logged_in)}; renderAuth();}
    finally {if (!(action === "start" && ["starting", "waiting_qr"].includes(state.auth?.state))) $(id).disabled = false;}
  });
}
$("logout-cancel").addEventListener("click", () => logoutDialog.close());
$("logout-confirm").addEventListener("click", async () => {
  const confirmButton = $("logout-confirm");
  confirmButton.disabled = true;
  $("logout-cancel").disabled = true;
  confirmButton.textContent = "正在退出…";
  try {
    state.auth = await api("/auth/douyin/logout", {method: "POST"});
    renderAuth();
    logoutDialog.close();
  } catch (error) {
    logoutDialog.close();
    state.auth = {...(state.auth || {}), state: "error", message: error.message};
    renderAuth();
  } finally {
    confirmButton.disabled = false;
    $("logout-cancel").disabled = false;
    confirmButton.textContent = "退出登录";
  }
});
logoutDialog.addEventListener("cancel", event => {
  if ($("logout-confirm").disabled) event.preventDefault();
});
$("login-qr").addEventListener("error", () => {$("login-qr").hidden = true; delete $("login-qr").dataset.session; $("account-message").textContent = "二维码暂未就绪，正在重新读取…";});
window.addEventListener("hashchange", route);
document.addEventListener("visibilitychange", () => {if (!document.hidden) refresh();});
route();
refresh();
setInterval(() => {if (!document.hidden) refresh();}, 3000);

document.addEventListener("pointerdown", event => {
  if (accountDialog.open && !accountDialog.contains(event.target) && !$("account-toggle").contains(event.target)) accountDialog.close();
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && accountDialog.open) accountDialog.close();
});

// Only the active sandboxed report may request a route change.
window.addEventListener("message", (event) => {
  if (state.page !== "report" || event.source !== $("report-frame").contentWindow) return;
  const message = event.data;
  if (message?.type === "report:resize" && Number.isFinite(message.height) && message.height > 0) {
    $("report-frame").style.height = Math.ceil(message.height) + "px";
  }
  if (message?.type === "report:navigate" && /^[a-f0-9]{32}$/.test(message.id)) location.hash = `report/${message.id}`;
  if (message?.type === "report:library") location.hash = "library";
});
$("report-frame").addEventListener("load", () => notice("report-loading", ""));
document.addEventListener("error", event => {
  if (event.target.matches?.(".report-cover img")) event.target.hidden = true;
}, true);
$("video-input").addEventListener("keydown", event => {
  if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && !$("import-submit").disabled) {
    event.preventDefault(); $("import-form").requestSubmit();
  }
});

function renderTopicSummary() {
  const summary = state.topicSummary;
  const panel = $("topic-summary");
  panel.hidden = !summary || summary.group_id !== state.activeGroup;
  if (panel.hidden) return;
  const sources = new Map(summary.sources.map((source, index) => [source.report_id, {...source, number: index + 1}]));
  const sections = [["common_themes", "共同主题"], ["consensus", "共识"], ["differences", "分歧与不同侧重"], ["actions", "行动建议"]];
  panel.innerHTML = `<div class="section-heading"><h2 id="topic-summary-heading">${escape(summary.title)}</h2><button id="download-topic-summary" class="library-button" type="button">下载综述</button></div><p class="muted">模型综合 · ${summary.sources.length} 份来源报告</p>${sections.map(([key, label]) => `<section><h3>${label}</h3>${summary[key].length ? `<ul>${summary[key].map((item) => `<li>${escape(item.text)} <span class="topic-citations">${item.source_ids.map((id) => {const source = sources.get(id); return source ? `<a href="#report/${encodeURIComponent(id)}" title="${escape(source.title)}">[${source.number}]</a>` : "";}).join(" ")}</span></li>`).join("")}</ul>` : '<p class="muted">现有资料不足以形成有来源支撑的结论。</p>'}</section>`).join("")}<section><h3>来源报告</h3><ol>${summary.sources.map((source) => `<li><a href="#report/${encodeURIComponent(source.report_id)}">${escape(source.title)}</a>${source.input_truncated ? '<span class="muted">（使用部分分析内容）</span>' : ""}</li>`).join("")}</ol></section>${summary.limitations.map((item) => `<p class="muted">${escape(item)}</p>`).join("")}`;
}

$("generate-group-summary").addEventListener("click", async () => {
  const group = state.groups.find((item) => item.id === state.activeGroup);
  if (!group || state.summarizingGroup) return;
  state.summarizingGroup = true;
  const button = $("generate-group-summary");
  button.disabled = true; button.textContent = "正在生成…";
  notice("library-feedback", `正在综合「${group.name}」全部报告，将调用分析模型。`);
  try {
    state.topicSummary = await api(`/report-groups/${encodeURIComponent(group.id)}/summary`, {method: "POST"});
    notice("library-feedback", "专题综述已生成，可点击来源编号回查，或下载保存。");
  } catch (error) {notice("library-feedback", error.message, true);}
  finally {state.summarizingGroup = false; button.textContent = "生成专题综述"; renderReports();}
});

$("topic-summary").addEventListener("click", (event) => {
  if (!event.target.closest("#download-topic-summary") || !state.topicSummary) return;
  const summary = state.topicSummary;
  const url = URL.createObjectURL(new Blob([summary.markdown.replaceAll("](/api/v1/reports/", `](${location.origin}/api/v1/reports/`)], {type: "text/markdown;charset=utf-8"}));
  const anchor = document.createElement("a");
  anchor.href = url; anchor.download = `${summary.title.replace(/[\\/:*?"<>|]/g, "_")}.md`;
  document.body.append(anchor); anchor.click(); anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
});
