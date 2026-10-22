# AGENTS.md — 视萃（ShiCui） 开发须知

## 环境

- Python：只用 `MediaCrawler/.venv/bin/python`（py3.11，uv 管理）。装依赖用 `uv pip install --python MediaCrawler/.venv/bin/python <pkg>`
- ffmpeg：`/opt/homebrew/bin/ffmpeg`（PATH 里可能没有）
- 跑流水线：`./run.sh "<抖音/B站/小红书链接>"`
- 断点续渲：`MediaCrawler/.venv/bin/python -m app.resume output/<run_dir>`
- 测试样本（勿删）：`output/douyin_20261005_142607/`

## 架构（数据流）

sources/links.py → sources/crawl.py（subprocess 调 MediaCrawler）→ sources/parse_meta.py → audio.py（ffmpeg）→ zgci.py（ASR+LLM）→ analyze.py（glm 结构化）→ render.py（单文件 report.html）+ pptx_export.py。编排：cli.py；断点：resume.py（读 manifest.json）。采集链已模块化到 app/sources/（含 auth/library/路由 routes_collect.py），商业构建可整体剥离。

- ZGCI：`hub.zgci.org`（SSL 证书坏，代码里 verify=False / curl 用 -k），key 在 `~/.hermes/.zgci_key`
- ASR：qwen-asr 整段直传（12 分钟实测可过）；超时/空结果自动降级 30s 分段
- LLM：glm，注意响应可能带 reasoning_content 字段

## 红线

1. report.html 必须单文件可离线打开，CDN 资源必须带降级
2. manifest.json 只加字段，不删不改名（resume 兼容）
3. MediaCrawler 目录内已有补丁（diff 备份在 docs/mediacrawler/local-patches.diff），改前先读；MediaCrawler/ 不再入库（嵌套仓库已解耦，.gitignore 忽略）
4. 抖音登录 = cookie 注入（base_config LOGIN_TYPE="cookie" + COOKIES），别改回扫码；secrets/douyin_cookie.txt 是 600 权限隐私文件，不要提交、不要打印
5. 用户可见文案全部中文

## 开发任务

见 SPEC.md（问题清单 + 优先级 + 验收标准 + 里程碑）。
