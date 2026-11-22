# AGENTS.md — 视萃（ShiCui） 开发须知

## 环境

- Python：项目根 `.venv`（py3.13，uv 管理）。装依赖：`uv pip install --python .venv/bin/python <pkg>`
- ffmpeg：`/opt/homebrew/bin/ffmpeg`（PATH 里可能没有）
- 跑流水线：`./run.sh "<抖音/B站/小红书链接>"`
- 起服务：`./run_api.sh`（默认 8080，`MVA_PORT` 可改）
- 断点续渲：`.venv/bin/python -m app.resume output/<run_dir>`
- 测试：`.venv/bin/python -m pytest tests/ --basetemp=.pytest_tmp/run`（沙箱下必须指定 basetemp）
- MCP：`.venv/bin/python -m app.mcp_server`（stdio，只读知识库）

## 架构（数据流）

sources/links.py → sources/crawl.py（yt-dlp）→ sources/parse_meta.py → audio.py（ffmpeg）→ zgci.py（ASR+LLM）→ analyze.py（glm 结构化）→ render.py（单文件 report.html）+ pptx_export.py。编排：cli.py；断点：resume.py（读 manifest.json）。采集链在 app/sources/，商业构建可整体剥离。

三条入口：

1. 链接：`POST /api/v1/jobs` → 走采集链
2. 本地上传：`POST /api/v1/uploads`（mp4/mov/mp3/m4a/wav/srt/vtt）→ `local://<目录>` → cli 的 local_file/subtitle_file 分支，跳过采集；有字幕直通转写（零 ASR 成本）
3. Agent：`app/mcp_server.py` 以 MCP 工具暴露知识库（list_reports / get_report / search_knowledge / get_transcript），只读、不依赖 FastAPI

另有两条交付层：

- 浏览器插件 `extension/`（MV3）：在抖音/B站/小红书播放页注入悬浮面板，复用入口 1 提交任务，面板内可让页面播放器跳到指定秒；CORS 已放行 `chrome-extension://`。
- 知识包 `GET /api/v1/reports/{id}/package`：`app/report_package.py` 打包 README（给 Agent 的说明书）+ report.html + 原文 + analysis.json，用户丢给 Agent 即可提炼成 skill。

额度：`config.estimate_credits` 按时长估（25000 + 1900×分钟 token），提交按上限冻结 → 处理中拿到真实时长后 `db.adjust_freeze` 校正 → 完成按真实 usage `db.settle_credits` 多退少补 → `ledger` 留痕。

- ZGCI：`hub.zgci.org`（SSL 证书坏，代码里 verify=False / curl 用 -k），key 在 `~/.hermes/.zgci_key`
- ASR：qwen-asr 整段直传（12 分钟实测可过）；超时/空结果自动降级 30s 分段
- LLM：glm，注意响应可能带 reasoning_content 字段

## 红线

1. report.html 必须单文件可离线打开，CDN 资源必须带降级
2. manifest.json 只加字段，不删不改名（resume 兼容）
3. MediaCrawler 目录内已有补丁（diff 备份在 docs/mediacrawler/local-patches.diff），改前先读；MediaCrawler/ 不再入库（嵌套仓库已解耦，.gitignore 忽略）
4. 抖音登录 = cookie 注入（base_config LOGIN_TYPE="cookie" + COOKIES），别改回扫码；secrets/douyin_cookie.txt 是 600 权限隐私文件，不要提交、不要打印
5. 用户可见文案全部中文
6. 额度账本是钱：freeze/settle/refund 的算术改动必须先跑 `tests/test_wallet.py`（曾有 actual 被扣两次的资损缺陷）
7. 报告页任何结构改动都要同步 `tests/test_report_ui.py` 与 `tests/test_evidence_links.py`（断言锚点在那里）

## 开发任务

见 SPEC.md（问题清单 + 优先级 + 验收标准 + 里程碑）。
