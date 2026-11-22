/* 视萃插件内容脚本：视频页一键分析 + 本地知识库。 */
(function () {
  if (window.__shicuiInjected) return;
  window.__shicuiInjected = true;

  const PHASES = {
    queued: "排队中", starting: "准备中", parse: "解析链接", crawl: "抓取视频",
    metadata: "读取信息", audio: "提取音频", transcribe: "转写中", analyze: "分析内容",
    render: "生成报告", complete: "已完成",
  };
  const STATUS = {
    queued: "等待处理", running: "处理中", paused: "已暂停",
    succeeded: "已完成", failed: "处理失败", cancelled: "已取消",
  };

  function videoPageUrl() {
    const url = new URL(location.href);
    if (url.hostname.endsWith("douyin.com")) {
      const modal = url.searchParams.get("modal_id");
      if (modal) return `https://www.douyin.com/video/${modal}`;
      const m = url.pathname.match(/\/video\/(\d+)/);
      if (m) return `https://www.douyin.com/video/${m[1]}`;
    }
    if (url.hostname.endsWith("bilibili.com")) {
      const m = url.pathname.match(/\/video\/(BV[0-9A-Za-z]+)/);
      if (m) return `https://www.bilibili.com/video/${m[1]}`;
    }
    if (url.hostname.endsWith("xiaohongshu.com")) {
      const m = url.pathname.match(/\/(?:explore|discovery\/item)\/([0-9a-f]+)/i);
      if (m) return `https://www.xiaohongshu.com/explore/${m[1]}`;
    }
    return "";
  }

  function sendBg(type, payload) {
    return new Promise((resolve) => {
      chrome.runtime.sendMessage(Object.assign({ type }, payload), (response) => {
        if (chrome.runtime.lastError) resolve({ ok: false, error: chrome.runtime.lastError.message });
        else resolve(response || { ok: false, error: "无响应" });
      });
    });
  }

  const api = (path, options) => sendBg("shicui:api", { path, options });

  function fmtClock(sec) {
    const s = Math.max(0, Math.floor(Number(sec) || 0));
    const m = Math.floor(s / 60);
    return `${m}:${String(s % 60).padStart(2, "0")}`;
  }

  function clockToSec(value) {
    const m = String(value || "").match(/^(?:(\d+):)?(\d+):(\d{2})$/);
    if (!m) return null;
    return Number(m[1] || 0) * 3600 + Number(m[2]) * 60 + Number(m[3]);
  }

  function escapeHtml(text) {
    return String(text == null ? "" : text).replace(/[&<>"']/g, (ch) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
    ));
  }

  function relTime(iso) {
    if (!iso) return "";
    const then = new Date(iso).getTime();
    if (!isFinite(then)) return "";
    const diff = Date.now() - then;
    const day = 86400000;
    if (diff < 3600000) return "刚刚";
    if (diff < day) return `${Math.floor(diff / 3600000)} 小时前`;
    if (diff < day * 7) return `${Math.floor(diff / day)} 天前`;
    return new Date(iso).toLocaleDateString("zh-CN", { month: "numeric", day: "numeric" });
  }

  /* ---------- 跳到页面自己的播放器 ---------- */
  function seekPage(sec) {
    const videos = Array.from(document.querySelectorAll("video"));
    const video = videos.sort((a, b) => (b.duration || 0) - (a.duration || 0))[0];
    if (!video || !isFinite(sec)) return false;
    const target = Math.max(0, Math.min(Number(sec), (video.duration || sec + 1) - 0.4));
    try {
      video.currentTime = target;
      if (video.paused) video.play().catch(() => {});
      video.scrollIntoView({ block: "center", behavior: "smooth" });
      return true;
    } catch (error) {
      return false;
    }
  }

  /* ---------- 面板骨架 ---------- */
  const host = document.createElement("div");
  host.id = "shicui-root";
  host.style.cssText = "position:fixed;z-index:2147483000;right:0;bottom:0;width:0;height:0;";
  const shadow = host.attachShadow({ mode: "open" });

  shadow.innerHTML = `
<style>
  :host { all: initial; }
  * { box-sizing: border-box; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; }
  .fab {
    position: fixed; right: 22px; bottom: 88px; width: 54px; height: 54px;
    border: 2px solid #14110F; background: #D9452B; color: #FDFBF6;
    font-size: 20px; font-weight: 800; cursor: pointer; box-shadow: 4px 4px 0 #14110F;
    display: grid; place-items: center; letter-spacing: -1px;
  }
  .fab:hover { transform: translate(2px, 2px); box-shadow: 2px 2px 0 #14110F; }
  .fab .dot {
    position: absolute; top: -5px; right: -5px; width: 12px; height: 12px;
    background: #1E7A4C; border: 2px solid #FDFBF6; border-radius: 50%; display: none;
  }
  .fab.has-dot .dot { display: block; }
  .panel {
    position: fixed; right: 22px; bottom: 88px; width: 396px; min-height: 420px;
    max-height: min(80vh, 700px);
    background: #FDFBF6; border: 2px solid #14110F; box-shadow: 6px 6px 0 #14110F;
    display: flex; flex-direction: column; color: #2A2621;
  }
  .panel[hidden] { display: none; }
  header {
    display: flex; align-items: center; gap: 6px; padding: 8px 10px;
    border-bottom: 2px solid #14110F; background: #F4F1E8;
  }
  .brand { font-weight: 800; font-size: 13px; color: #14110F; margin-right: 2px; }
  .pages { display: flex; gap: 4px; flex: 1; }
  .pages button {
    border: 2px solid transparent; background: transparent; padding: 3px 8px;
    font-size: 11.5px; font-weight: 700; color: #6E675E; cursor: pointer;
  }
  .pages button[aria-selected="true"] {
    border-color: #14110F; background: #FDFBF6; color: #14110F; box-shadow: 2px 2px 0 #14110F;
  }
  .icon-btn {
    border: 2px solid #14110F; background: #FDFBF6; width: 24px; height: 24px;
    cursor: pointer; font-size: 14px; line-height: 1; display: grid; place-items: center; color: #14110F;
  }
  .page { display: flex; flex-direction: column; min-height: 0; }
  .page[hidden] { display: none; }
  .body { overflow: auto; padding: 12px; min-height: 240px; max-height: min(56vh, 470px); text-align: left; }
  .head-block { padding: 12px 12px 6px; text-align: left; }
  .lede { font-size: 14px; line-height: 1.7; color: #14110F; font-weight: 600; margin: 0 0 8px; }
  .sub { font-size: 12px; line-height: 1.75; color: #6E675E; margin: 0 0 12px; }
  .meta { font-size: 11.5px; color: #6E675E; margin: 0 0 10px; line-height: 1.6; }
  .big-title { font-size: 14px; font-weight: 800; color: #14110F; margin: 0 0 6px; line-height: 1.45; }
  .waiting { padding: 16px 14px 6px; display: flex; flex-direction: column; gap: 9px; }
  .waiting p { margin: 0; font-size: 12.5px; line-height: 1.6; color: #6E675E; }
  .phase { font-weight: 700; color: #14110F; font-size: 13px; }
  .bar { height: 10px; border: 2px solid #14110F; background: #EAE5DA; padding: 1px; }
  .bar > i { display: block; height: 100%; background: #D9452B; width: 0; transition: width .3s; }
  .cta { padding: 0 14px 14px; display: flex; gap: 8px; }
  .cta button, .cta a {
    flex: 1; border: 2px solid #14110F; padding: 8px; font-size: 12px; font-weight: 700;
    background: #FDFBF6; color: #14110F; cursor: pointer; text-align: center; text-decoration: none;
    box-shadow: 2px 2px 0 #14110F;
  }
  .cta button.primary { background: #14110F; color: #FDFBF6; box-shadow: 2px 2px 0 #D9452B; }
  .cta button:disabled { opacity: .5; cursor: not-allowed; }
  .cost {
    border: 2px solid #14110F; background: #F4F1E8; padding: 9px 11px;
    font-size: 12px; line-height: 1.7; color: #14110F;
  }
  .cost b { font-family: ui-monospace, Menlo, monospace; color: #D9452B; }
  .tabs { display: flex; border-bottom: 2px solid #14110F; border-top: 2px solid #14110F; }
  .tabs button {
    flex: 1; border: 0; background: transparent; padding: 8px 2px; font-size: 12px;
    font-weight: 700; color: #6E675E; cursor: pointer; border-bottom: 3px solid transparent;
  }
  .tabs button[aria-selected="true"] { color: #14110F; border-bottom-color: #D9452B; background: #F4F1E8; }
  .view { overflow: auto; padding: 12px; max-height: min(46vh, 380px); text-align: left; }
  .view[hidden] { display: none; }
  .view p, .view .item, .view .tree div { text-align: left; }
  .item { border-top: 1px solid #E4DED2; padding: 9px 0; }
  .item:first-of-type { border-top: 0; }
  .item h4 { margin: 0 0 4px; font-size: 13px; color: #14110F; display: flex; gap: 6px; align-items: baseline; }
  .item h4 span {
    font: 700 10px ui-monospace, Menlo, monospace; background: #14110F; color: #FDFBF6; padding: 0 5px;
  }
  .item p { margin: 0; font-size: 12px; line-height: 1.65; color: #2A2621; }
  .quote {
    display: block; width: 100%; text-align: left; margin-top: 6px; border: 0;
    border-left: 3px solid #D9452B; background: #EAE5DA; padding: 7px 8px;
    font-size: 11.5px; line-height: 1.6; color: #4A443B; cursor: pointer; min-height: 34px;
  }
  .quote:hover { background: #FBEAE5; }
  .quote b { font-family: ui-monospace, Menlo, monospace; color: #D9452B; margin-right: 5px; }
  .tree { font-size: 12px; line-height: 1.9; color: #2A2621; }
  .tree div { padding-left: calc(var(--d) * 12px); }
  .tree div.root { font-weight: 800; color: #14110F; }
  .tree div.branch { font-weight: 700; color: #14110F; }
  .line {
    display: block; width: 100%; text-align: left; border: 0; background: transparent;
    padding: 6px; font-size: 12px; line-height: 1.7; color: #2A2621; cursor: pointer;
    border-left: 3px solid transparent; min-height: 32px;
  }
  .line:hover { background: #F4F1E8; border-left-color: #D9452B; }
  .line b { font: 700 10px ui-monospace, Menlo, monospace; color: #D9452B; margin-right: 6px; }
  .footer {
    display: flex; gap: 8px; padding: 10px 12px; border-top: 2px solid #14110F; background: #F4F1E8;
  }
  .footer button, .footer a {
    flex: 1; border: 2px solid #14110F; padding: 7px 8px; font-size: 12px; font-weight: 700;
    background: #FDFBF6; color: #14110F; cursor: pointer; text-align: center; text-decoration: none;
    box-shadow: 2px 2px 0 #14110F;
  }
  .footer button.primary { background: #14110F; color: #FDFBF6; box-shadow: 2px 2px 0 #D9452B; }
  .err { color: #D9452B; font-size: 12px; line-height: 1.65; margin: 0; }
  .row {
    display: block; width: 100%; text-align: left; border: 0; border-top: 1px solid #E4DED2;
    background: transparent; padding: 10px 4px; cursor: pointer;
  }
  .row:hover { background: #F4F1E8; }
  .row strong { display: block; font-size: 12.5px; color: #14110F; line-height: 1.5; margin-bottom: 3px; }
  .row small {
    display: block; font-size: 10.5px; color: #6E675E; font-family: ui-monospace, Menlo, monospace;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .row .spend { color: #D9452B; font-weight: 700; }
  .search {
    width: 100%; border: 2px solid #14110F; background: #FDFBF6; padding: 6px 8px;
    font-size: 12px; color: #14110F; margin-bottom: 8px;
  }
  .back {
    display: inline-flex; align-items: center; gap: 4px; border: 2px solid #14110F;
    background: #FDFBF6; padding: 2px 8px; font-size: 11px; font-weight: 700; cursor: pointer;
    color: #14110F; margin-bottom: 10px;
  }
  .setting { display: flex; gap: 6px; align-items: center; font-size: 11px; color: #6E675E; margin-bottom: 8px; }
  .setting input {
    flex: 1; border: 2px solid #14110F; background: #FDFBF6; padding: 4px 6px;
    font: 11px ui-monospace, Menlo, monospace; color: #14110F;
  }
  .note { border-left: 3px solid #D9452B; background: #F4F1E8; padding: 8px 10px; font-size: 11.5px; line-height: 1.7; color: #4A443B; margin: 0 0 10px; }
</style>

<button class="fab" title="用视萃分析这个视频">萃<span class="dot"></span></button>

<section class="panel" hidden>
  <header>
    <span class="brand">视萃</span>
    <nav class="pages">
      <button data-page="video" aria-selected="true">当前</button>
      <button data-page="library" aria-selected="false">知识库</button>
      <button data-page="settings" aria-selected="false">设置</button>
    </nav>
    <button class="icon-btn" data-role="close" title="收起">×</button>
  </header>

  <div class="page" data-page-panel="video">
    <div class="waiting" data-role="video-body">
      <p class="phase" data-role="phase">准备开始</p>
      <div class="bar"><i data-role="progress"></i></div>
      <p data-role="hint">正在识别当前视频…</p>
    </div>
  </div>

  <div class="page" data-page-panel="report" hidden>
    <div class="head-block">
      <button class="back" data-role="back">← 返回</button>
      <p class="big-title" data-role="report-title"></p>
      <p class="meta" data-role="report-meta"></p>
    </div>
    <nav class="tabs" data-role="tabs">
      <button data-view="overview" aria-selected="true">概览</button>
      <button data-view="points" aria-selected="false">观点</button>
      <button data-view="mindmap" aria-selected="false">导图</button>
      <button data-view="transcript" aria-selected="false">原文</button>
    </nav>
    <div class="view" data-view="overview"></div>
    <div class="view" data-view="points" hidden></div>
    <div class="view" data-view="mindmap" hidden></div>
    <div class="view" data-view="transcript" hidden></div>
    <div class="footer">
      <button class="primary" data-role="save">保存知识包</button>
      <a data-role="full" target="_blank" rel="noopener">完整报告</a>
    </div>
  </div>

  <div class="page" data-page-panel="library" hidden>
    <div class="body">
      <input class="search" data-role="search" type="search" placeholder="搜标题、作者…">
      <div data-role="library-list"><p class="sub">正在读取…</p></div>
    </div>
  </div>

  <div class="page" data-page-panel="settings" hidden>
    <div class="body">
      <p class="note">音轨仅用于转写，原始视频不上传、不保存。转写文本与分析结果存在你自己的服务里。</p>
      <div class="setting"><span>服务地址</span><input data-role="base" placeholder="http://127.0.0.1:8080"></div>
      <div class="cta" style="padding:0;">
        <button data-role="save-base">保存并检测</button>
        <button data-role="open-full">打开 Web 端</button>
      </div>
      <p class="sub" style="margin-top:12px;">Agent 接入：把知识包 zip 直接丢给 Hermes，它会按包内 README 提炼成 skill。</p>
    </div>
  </div>
</section>
`;

  document.documentElement.appendChild(host);

  const $ = (role) => shadow.querySelector(`[data-role="${role}"]`);
  const panel = shadow.querySelector(".panel");
  const fab = shadow.querySelector(".fab");
  const views = {
    // 必须限定 .view：页签按钮也带 data-view，否则会把内容渲染进按钮里
    overview: shadow.querySelector('.view[data-view="overview"]'),
    points: shadow.querySelector('.view[data-view="points"]'),
    mindmap: shadow.querySelector('.view[data-view="mindmap"]'),
    transcript: shadow.querySelector('.view[data-view="transcript"]'),
  };

  const state = {
    reportId: null,
    detail: null,
    pollTimer: null,
    base: "http://127.0.0.1:8080",
    page: "video",
    returnPage: "video",
    reports: [],
    busy: false,
  };

  function switchPage(name) {
    if (name !== "report") state.returnPage = name === "library" ? "library" : "video";
    state.page = name;
    shadow.querySelectorAll("[data-page-panel]").forEach((node) => {
      node.hidden = node.getAttribute("data-page-panel") !== name;
    });
    shadow.querySelectorAll(".pages button").forEach((btn) => {
      // 报告详情是子页面，不高亮任何一级页签，避免「明明在看报告，知识库却是选中态」
      const active = name !== "report" && btn.dataset.page === name;
      btn.setAttribute("aria-selected", String(active));
    });
    if (name === "library") loadLibrary();
  }

  /* ---------- 视频页状态 ---------- */
  function videoBody(html) {
    $("video-body").innerHTML = html;
  }

  function showIdle(message) {
    videoBody(`<p class="err">${escapeHtml(message)}</p>
      <p class="sub" style="margin:0;">支持的页面：抖音视频页、B站视频页、小红书笔记页。</p>`);
  }

  function showProgress(phase, percent, hint) {
    videoBody(`
      <p class="phase">${escapeHtml(phase)}</p>
      <div class="bar"><i style="width:${Math.max(4, Math.min(100, Number(percent) || 0))}%"></i></div>
      <p>${escapeHtml(hint || "")}</p>`);
  }

  function showReadyToStart(url) {
    const title = (document.title || "").replace(/\s*[-|｜].*$/, "").slice(0, 80) || "当前视频";
    videoBody(`
      <p class="big-title">${escapeHtml(title)}</p>
      <p class="meta">${escapeHtml(new URL(url).hostname.replace(/^www\./, ""))}</p>
      <div class="cost" data-role="cost">正在估算消耗…</div>
      <div class="cta" style="padding:10px 0 0;">
        <button class="primary" data-role="start">开始分析</button>
      </div>
      <p class="sub" style="margin:10px 0 0;">分析通常 1–3 分钟，期间可以继续看视频，不会打断你。</p>`);
    $("start").addEventListener("click", () => submitJob(url));
    api("/api/v1/credits/estimate").then((res) => {
      const node = $("cost");
      if (!node) return;
      if (!res.ok) { node.textContent = "额度暂不可读，仍可提交。"; return; }
      const est = res.data;
      node.innerHTML = `预计消耗 <b>${est.low}–${est.high} 点</b>（按时长结算，多退少补）<br>
        当前余额 <b>${Number(est.wallet.available).toFixed(1)} 点</b>`;
      if (!est.affordable) {
        const btn = $("start");
        if (btn) { btn.disabled = true; btn.textContent = "余额不足，先充值"; }
      }
    });
  }

  function showExisting(report, url) {
    videoBody(`
      <p class="phase">这个视频你分析过</p>
      <p class="big-title">${escapeHtml(report.title || "已生成的报告")}</p>
      <p class="meta">${escapeHtml(report.author || "")}${report.duration_sec ? " · " + fmtClock(report.duration_sec) : ""}
        · ${escapeHtml(relTime(report.created_at))} · 消耗 ${Number(report.credit_settled || 0).toFixed(2)} 点</p>
      ${report.one_liner ? `<p class="sub">${escapeHtml(report.one_liner)}</p>` : ""}
      <div class="cta" style="padding:0;">
        <button class="primary" data-role="open-existing">打开报告</button>
        <button data-role="force">重新分析</button>
      </div>`);
    $("open-existing").addEventListener("click", () => openReport(report.id));
    $("force").addEventListener("click", async () => {
      if (!confirm("重新分析会再扣一次额度，确定？")) return;
      submitJob(url);
    });
  }

  /* ---------- 提交流程 ---------- */
  async function prepare() {
    const url = videoPageUrl();
    if (!url) { showIdle("当前页面不是可识别的视频页。"); return; }
    showProgress("检查中", 8, "看看这个视频之前有没有分析过…");
    const res = await api(`/api/v1/reports/lookup?url=${encodeURIComponent(url)}`);
    if (!res.ok) {
      // 查不到不代表不能分析，继续走提交
      showReadyToStart(url);
      return;
    }
    if (res.data.found && res.data.report) showExisting(res.data.report, url);
    else showReadyToStart(url);
  }

  async function submitJob(url) {
    if (state.busy) return;
    state.busy = true;
    showProgress("提交中", 10, "正在创建任务…");
    const res = await api("/api/v1/jobs", { method: "POST", body: { urls: [url] } });
    state.busy = false;
    if (!res.ok) { showError(res.error); return; }
    const job = (res.data.jobs || [])[0];
    if (!job) { showError("服务没有返回任务。"); return; }
    const est = res.data.estimate;
    showProgress("排队中", 6, est
      ? `预计 ${est.low}–${est.high} 点，完成后按真实用量结算。可以继续看视频。`
      : "已提交，等待处理…");
    poll(job.id);
  }

  function showError(message) {
    videoBody(`<p class="err">${escapeHtml(message)}</p>
      <p class="sub" style="margin:0;">确认本机已运行 ./run_api.sh；端口不同可在「设置」里改。</p>`);
    fab.classList.remove("has-dot");
  }

  function poll(jobId) {
    if (state.pollTimer) clearTimeout(state.pollTimer);
    const tick = async () => {
      const res = await api(`/api/v1/jobs/${jobId}`);
      if (!res.ok) { showError(res.error); return; }
      const job = res.data.job;
      const percent = job.progress || 0;
      if (job.status === "succeeded") {
        state.pollTimer = null;
        showProgress("已完成", 100, "正在载入报告…");
        await finishJob(jobId);
        return;
      }
      if (["failed", "cancelled"].includes(job.status)) {
        state.pollTimer = null;
        showError(job.error || "任务失败，本次额度已退还");
        return;
      }
      showProgress(PHASES[job.phase] || STATUS[job.status] || "处理中", percent,
        `已处理 ${percent}% · 可以继续看视频，处理不会中断`);
      state.pollTimer = setTimeout(tick, 2500);
    };
    tick();
  }

  async function finishJob(jobId) {
    const list = await api("/api/v1/reports?limit=100");
    if (!list.ok) { showError(list.error); return; }
    const report = (list.data.reports || []).find((item) => item.job_id === jobId);
    if (!report) { showError("任务完成但没找到报告记录。"); return; }
    fab.classList.add("has-dot");
    state.returnPage = "video";
    await openReport(report.id);
  }

  /* ---------- 报告渲染 ---------- */
  async function openReport(reportId) {
    switchPage("report");
    $("report-title").textContent = "正在载入…";
    $("report-meta").textContent = "";
    Object.values(views).forEach((node) => { node.innerHTML = ""; });
    const detail = await api(`/api/v1/reports/${encodeURIComponent(reportId)}`);
    if (!detail.ok) {
      $("report-title").textContent = "报告读取失败";
      $("report-meta").textContent = detail.error || "";
      return;
    }
    state.reportId = reportId;
    state.detail = detail.data;
    const report = detail.data.report || {};
    const manifest = detail.data.manifest || {};
    const analysis = manifest.analysis || {};
    $("report-title").textContent = report.title || "未命名报告";
    const bits = [report.author, report.platform];
    const spent = Number(report.credit_settled || 0);
    if (spent > 0) bits.push(`消耗 ${spent.toFixed(2)} 点`);
    bits.push(relTime(report.created_at));
    $("report-meta").textContent = bits.filter(Boolean).join(" · ");
    renderOverview(analysis);
    renderPoints(analysis);
    renderMindmap(analysis.mindmap_md || "");
    renderTranscript(reportId);
    $("full").href = `${state.base}/#report/${reportId}`;
    switchView("overview");
  }

  function switchView(name) {
    shadow.querySelectorAll(".tabs button").forEach((btn) => {
      btn.setAttribute("aria-selected", String(btn.dataset.view === name));
    });
    Object.entries(views).forEach(([key, node]) => { node.hidden = key !== name; });
  }

  function renderOverview(analysis) {
    const knowledge = analysis.knowledge || {};
    const points = (knowledge.viewpoints || analysis.core_points || []).slice(0, 4);
    const items = points.map((item, i) => `
      <div class="item">
        <h4><span>${String(i + 1).padStart(2, "0")}</span>${escapeHtml(item.title || "要点")}</h4>
        <p>${escapeHtml(item.claim || item.detail || "")}</p>
      </div>`).join("");
    views.overview.innerHTML = `
      <p class="lede">${escapeHtml(analysis.one_liner || "")}</p>
      ${knowledge.core_thesis ? `<p class="sub">${escapeHtml(knowledge.core_thesis)}</p>` : ""}
      ${items || '<p class="sub">这份内容没有结构化观点。</p>'}`;
  }

  function renderPoints(analysis) {
    const knowledge = analysis.knowledge || {};
    const evidenceById = {};
    (knowledge.evidence || []).forEach((e) => { evidenceById[e.id] = e; });
    const rows = (knowledge.viewpoints || analysis.core_points || []).map((item, i) => {
      const proofs = (item.evidence_ids || []).slice(0, 2).map((id) => {
        const ev = evidenceById[id];
        if (!ev || !ev.quote) return "";
        const sec = clockToSec(ev.time);
        return `<button class="quote" data-seek="${sec == null ? "" : sec}">
          <b>${escapeHtml(ev.time || "")}</b>${escapeHtml(ev.quote)}</button>`;
      }).join("");
      return `<div class="item">
        <h4><span>${String(i + 1).padStart(2, "0")}</span>${escapeHtml(item.title || "观点")}</h4>
        <p>${escapeHtml(item.claim || item.detail || "")}</p>${proofs}
      </div>`;
    }).join("");
    views.points.innerHTML = rows || '<p class="sub">没有结构化观点。</p>';
  }

  function renderMindmap(markdown) {
    if (!markdown) { views.mindmap.innerHTML = '<p class="sub">没有生成思维导图。</p>'; return; }
    const rows = markdown.split(/\r?\n/).filter(Boolean).map((line) => {
      const heading = line.match(/^(#{1,6})\s+(.*)$/);
      if (heading) {
        const depth = heading[1].length - 1;
        const cls = depth === 0 ? "root" : depth === 1 ? "branch" : "";
        return `<div class="${cls}" style="--d:${depth}">${escapeHtml(heading[2])}</div>`;
      }
      const bullet = line.match(/^(\s*)[-*+]\s+(.*)$/);
      if (bullet) {
        const depth = Math.floor(bullet[1].length / 2) + 1;
        return `<div style="--d:${depth}">· ${escapeHtml(bullet[2])}</div>`;
      }
      return "";
    }).join("");
    views.mindmap.innerHTML = `<div class="tree">${rows}</div>`;
  }

  async function renderTranscript(reportId) {
    views.transcript.innerHTML = '<p class="sub">正在读取原文…</p>';
    const res = await api(`/api/v1/reports/${reportId}/artifacts/transcript.txt`);
    if (!res.ok) { views.transcript.innerHTML = `<p class="err">${escapeHtml(res.error)}</p>`; return; }
    const text = typeof res.data === "string" ? res.data : (res.data && res.data.raw) || "";
    const rows = text.split(/\r?\n/).filter(Boolean).map((line) => {
      const match = line.match(/^\[((?:\d+:)?\d+:\d{2})\]\s*(.*)$/);
      if (!match) {
        return line.length > 4 && !/^https?:/.test(line)
          ? `<div class="line">${escapeHtml(line)}</div>` : "";
      }
      const sec = clockToSec(match[1]);
      return `<button class="line" data-seek="${sec == null ? "" : sec}">
        <b>${escapeHtml(match[1])}</b>${escapeHtml(match[2])}</button>`;
    }).join("");
    views.transcript.innerHTML = rows || '<p class="sub">原文稿为空。</p>';
  }

  /* ---------- 知识库 ---------- */
  async function loadLibrary() {
    const list = $("library-list");
    list.innerHTML = '<p class="sub">正在读取…</p>';
    const res = await api("/api/v1/reports?limit=200");
    if (!res.ok) {
      list.innerHTML = `<p class="err">${escapeHtml(res.error)}</p>
        <p class="sub" style="margin:0;">确认本机服务已启动。</p>`;
      return;
    }
    state.reports = res.data.reports || [];
    renderLibrary();
  }

  function renderLibrary() {
    const keyword = ($("search").value || "").trim().toLowerCase();
    const rows = state.reports.filter((item) => {
      if (!keyword) return true;
      return `${item.title || ""} ${item.author || ""}`.toLowerCase().includes(keyword);
    });
    if (!rows.length) {
      $("library-list").innerHTML = `<p class="sub">${state.reports.length
        ? "没有匹配的报告。"
        : "还没有报告。去视频页点「萃」开始第一份。"}</p>`;
      return;
    }
    $("library-list").innerHTML = rows.map((item) => {
      const spent = Number(item.credit_settled || 0);
      const bits = [item.author || "作者未记录", relTime(item.created_at)];
      if (spent > 0) bits.push(`消耗 ${spent.toFixed(2)} 点`);
      return `<button class="row" data-report="${escapeHtml(item.id)}">
        <strong>${escapeHtml(item.title || "未命名报告")}</strong>
        <small>${bits.map(escapeHtml).join(" · ")}</small>
      </button>`;
    }).join("");
  }

  /* ---------- 事件 ---------- */
  fab.addEventListener("click", () => {
    panel.hidden = !panel.hidden;
    if (panel.hidden) return;
    fab.classList.remove("has-dot");
    // 每次打开都回到「当前视频」，但正在跑的任务不能被重置
    if (state.page !== "video") switchPage("video");
    if (!state.pollTimer) prepare();
  });

  $("close").addEventListener("click", () => { panel.hidden = true; });
  $("back").addEventListener("click", () => switchPage(state.returnPage));

  shadow.querySelectorAll(".pages button").forEach((btn) => {
    btn.addEventListener("click", () => switchPage(btn.dataset.page));
  });
  shadow.querySelectorAll(".tabs button").forEach((btn) => {
    btn.addEventListener("click", () => switchView(btn.dataset.view));
  });

  $("search").addEventListener("input", renderLibrary);

  $("library-list").addEventListener("click", (event) => {
    const row = event.target.closest("[data-report]");
    if (!row) return;
    state.returnPage = "library";
    openReport(row.getAttribute("data-report"));
  });

  shadow.addEventListener("click", (event) => {
    const target = event.target.closest("[data-seek]");
    if (!target) return;
    const raw = target.getAttribute("data-seek");
    if (raw === "" || raw == null) return;
    if (!seekPage(Number(raw))) target.style.borderLeftColor = "#9A9388";
  });

  $("save").addEventListener("click", async () => {
    if (!state.reportId) return;
    const title = ((state.detail && state.detail.report && state.detail.report.title) || "视频知识包")
      .replace(/[\\/:*?"<>|]+/g, "-").slice(0, 60);
    const res = await sendBg("shicui:download", { reportId: state.reportId, filename: `${title}-知识包.zip` });
    $("save").textContent = res.ok ? "已保存" : "保存失败";
    setTimeout(() => { $("save").textContent = "保存知识包"; }, 2000);
  });

  $("save-base").addEventListener("click", async () => {
    const value = $("base").value.trim().replace(/\/+$/, "") || "http://127.0.0.1:8080";
    await chrome.storage.local.set({ shicuiBase: value });
    state.base = value;
    const res = await sendBg("shicui:ping", {});
    $("save-base").textContent = res.ok ? "已连接" : "连接失败";
    setTimeout(() => { $("save-base").textContent = "保存并检测"; }, 2000);
  });

  $("open-full").addEventListener("click", () => {
    window.open(`${state.base}/#library`, "_blank");
  });

  chrome.storage.local.get("shicuiBase", (stored) => {
    state.base = (stored.shicuiBase || "http://127.0.0.1:8080").replace(/\/+$/, "");
    $("base").value = state.base;
  });
})();
