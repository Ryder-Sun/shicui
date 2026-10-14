<p align="center">
  <img src="docs/brand/logo.png" alt="视萃标志" width="160">
</p>

# 视萃 · ShiCui

**把视频里的知识，留下来。**

视萃将抖音、B站和小红书的视频链接转为可回查原文的知识报告，支持转写、观点提炼、思维导图、演示提纲和本地知识库。你可以在浏览器中批量处理视频，也可以通过命令行生成报告。

## 你可以做什么

- **视频转知识报告**：查看核心概括、时间轴、核心观点、思维导图和结构化摘要，回查对应转写内容。
- **导出与复习**：生成 HTML、Markdown、演示稿和转写；在本机服务中按需导出 PDF。
- **管理本地知识库**：搜索报告、建立分组、批量移动与下载；移除知识库条目时保留本地来源文件。
- **复用已有知识**：将整个报告分组导出为 Skill 压缩包，包含知识参考、来源索引、HTML 报告、分析数据与原文稿。
- **处理任务与恢复**：查看批量任务进度、暂停、继续和重试；已有分析可以单独重新渲染。
- **同步抖音素材**：从登录账号的点赞与收藏页面收集候选内容，并按时长和类别筛选后提交分析。

## 首次安装

以下步骤以 macOS 为例。项目使用 Python 3.11，所有 Python 命令都通过 `MediaCrawler/.venv/bin/python` 执行。你需要先安装 Git、[uv](https://docs.astral.sh/uv/) 和 ffmpeg，并准备可用的 ZGCI Hub API 密钥。

### 1. 获取项目与依赖

```bash
git clone https://github.com/Ryder-Sun/shicui.git
cd shicui
uv sync --directory MediaCrawler --python 3.11
uv pip install --python MediaCrawler/.venv/bin/python python-pptx
MediaCrawler/.venv/bin/python -m playwright install chromium
```

采集源码随项目放在 `MediaCrawler/`，其中包含本地补丁。`python-pptx` 用于生成演示稿；未安装时系统跳过 PPTX 导出，仍生成 HTML 和 Markdown。

检查音视频工具与命令入口：

```bash
ffmpeg -version
ffprobe -version
./run.sh --help
```

脚本会将 `/opt/homebrew/bin` 和 `/usr/local/bin` 加入 PATH。音频工具若不在 PATH 中，代码回退到 `/opt/homebrew/bin/ffmpeg` 与 `/opt/homebrew/bin/ffprobe`。

### 2. 配置模型密钥

将你的 ZGCI Hub API 密钥写入 `~/.hermes/.zgci_key`，文件仅包含密钥本身，然后限制文件权限：

```bash
mkdir -p ~/.hermes
touch ~/.hermes/.zgci_key
chmod 600 ~/.hermes/.zgci_key
```

用本地编辑器填写密钥，不要将密钥写入仓库或命令示例。默认服务地址为 `https://hub.zgci.org`，转写模型为 `qwen-asr`，分析模型为 `glm`。可使用以下兼容配置：

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| `MVA_ZGCI_BASE` | `https://hub.zgci.org` | 模型服务地址 |
| `MVA_ASR_MODEL` | `qwen-asr` | 语音转写模型 |
| `MVA_LLM_MODEL` | `glm` | 结构化分析模型 |
| `MVA_PORT` | `8080` | 本机服务端口 |

当前模型客户端关闭 TLS 证书校验，以兼容现有 Hub 连接。音频与分析请求需要网络，并发送到配置的模型服务。

### 3. 启动并连接抖音

```bash
./run_api.sh
```

打开 [本机应用](http://127.0.0.1:8080/)，进入账号页，按页面提示使用抖音 App 扫码。登录模块将登录态保存到本地私有文件；后续采集继续使用 Cookie 注入模式。

粘贴一个视频链接并提交，完成后在知识库中查看报告。页面可以接收单个链接或批量输入；首次处理需要下载视频并调用转写与分析服务。

## 命令行使用

在项目根目录运行：

```bash
./run.sh "https://www.douyin.com/video/实际视频编号"
```

你也可以粘贴包含链接的平台分享文本。示例中的视频编号需要替换为实际内容；抖音采集需要先完成上述本机登录。

| 参数 | 用途 |
| --- | --- |
| `--no-comments` | 跳过评论采集 |
| `--login` | 强制打开可见浏览器窗口 |
| `--out` | 指定输出根目录，默认为 `output/` |

例如，跳过评论：

```bash
./run.sh "https://www.douyin.com/video/实际视频编号" --no-comments
```

`--login` 控制窗口可见性，不会切换爬虫登录模式。当前流水线对抖音、B站和小红书都传入 `--lt cookie`；B站和小红书需要各自有效的登录配置，本机账号页目前只提供抖音登录。

## 生成的文件

任务完成后，产物保存在 `output/<视频标题>/`。同名目录自动追加「（2）」「（3）」等后缀；采集过程中使用平台与时间戳作为临时目录名。

| 文件 | 内容 |
| --- | --- |
| `report.html` | 可离线阅读的知识报告，正文与封面包含在单个 HTML 文件中 |
| `summary.md` | 核心主张、时间线、推导洞察与待验证内容 |
| `mindmap.md` | Markdown 思维导图 |
| `slides.md` | Marp 格式演示提纲 |
| `slides.pptx` | 16:9 演示稿，需要安装 `python-pptx` |
| `transcript.txt` | 标题、来源链接和转写全文；分段转写附段落时间标记 |
| `transcript.srt` | 根据分段标记生成的字幕，仅在转写含时间标记时生成 |
| `manifest.json` | 元数据、分析结果、分析草稿、模型信息和原始输入 |
| `audio.wav` | 提取后的 16 kHz 单声道音频 |
| `crawl/` | 采集得到的媒体文件与 JSONL 记录 |
| `crawler.log` | 采集日志，用于排查失败原因 |

你可以双击 `report.html` 阅读正文。HTML 内的原视频播放仍依赖同目录媒体文件或网络来源；只分享 HTML 不会附带视频。时间标记按转写分段生成，不是逐字对齐字幕。

本机服务用 `output/mva.sqlite3` 保存任务与报告索引。启动时会导入尚未收录的完整 CLI 报告，利用已有分析重新渲染 HTML，不重新采集或调用模型。默认输出目录之外的报告不会自动进入知识库。

## 断点续渲染

如果已生成 `manifest.json` 与 `transcript.txt`，你可以跳过采集、转写和分析，重新生成 HTML 与 PPTX。将示例路径替换为实际报告目录：

```bash
MediaCrawler/.venv/bin/python -m app.resume "output/视频标题"
```

保留采集和转写，重新执行三轮知识分析并更新报告：

```bash
MediaCrawler/.venv/bin/python -m app.resume "output/视频标题" --reanalyze
```

`--reanalyze` 需要有效的模型密钥和网络，会重新调用分析模型。任务页的失败重试是另一条恢复路径：缓存元数据与音频完整时复用采集结果，继续转写和分析；缓存不足时重新采集。暂停与取消在流水线检查点生效，正在执行的外部请求可能需要等待返回。

`output/douyin_20261005_142607/` 是本地测试样本，保留用于回归检查；它与其他输出内容均不随仓库发布。

## 本机 API

`./run_api.sh` 默认绑定 `127.0.0.1:8080`。打开 [接口文档](http://127.0.0.1:8080/docs) 查看完整请求与响应结构。以下命令验证服务可用：

```bash
curl --fail http://127.0.0.1:8080/api/v1/health
```

提交链接的请求体使用 `urls` 数组，也可使用 `text` 字段传入一行一个链接的批量文本；`no_comments` 控制评论采集。成功提交返回 HTTP 202，响应包含 `jobs` 与 `rejected`，后者记录未接受的输入及原因。

| 功能 | 接口 |
| --- | --- |
| 抖音登录 | `POST /api/v1/auth/douyin/start`；`GET /api/v1/auth/douyin/status` |
| 提交与查询任务 | `POST /api/v1/jobs`；`GET /api/v1/jobs`；`GET /api/v1/jobs/{id}` |
| 暂停、继续、取消、重试 | `POST /api/v1/jobs/{id}/{pause\|resume\|cancel\|retry}` |
| 删除任务记录 | `DELETE /api/v1/jobs/{id}` |
| 任务事件流 | `GET /api/v1/events`，使用 SSE |
| 报告列表与分析数据 | `GET /api/v1/reports`；`GET /api/v1/reports/{id}` |
| 阅读与导出 | `GET /api/v1/reports/{id}/view`；`GET /api/v1/reports/{id}/export/{html\|md\|pdf}` |
| 批量下载或移除 | `POST /api/v1/reports/batch-download`；`POST /api/v1/reports/batch-delete` |
| 知识库分组 | `GET/POST /api/v1/report-groups`；`PATCH/DELETE /api/v1/report-groups/{id}` |
| 自动分组与批量移动 | `POST /api/v1/report-groups/auto`；`POST /api/v1/report-groups/move` |
| 分组转 Skill | `POST /api/v1/report-groups/{id}/skill` |
| 同步抖音候选素材 | `POST /api/v1/library/sync`；`GET /api/v1/library/sync/status` |
| 素材与分类汇总 | `GET /api/v1/library/items`；`GET /api/v1/groups` |

删除报告仅从知识库移除条目，不删除对应视频、转写或报告文件；删除分组也保留报告。一键分组只整理未分组报告，已有手动分组继续保留。

选择分组后导出的 Skill 压缩包包含该组全部来源，搜索与勾选范围不会缩小导出内容。缺少 HTML、分析数据或原文稿时，接口提示补齐。解压后，将其中生成的 `mva-group-*` 文件夹放入 `~/.codex/skills/`，即可供支持 Skill 的助手使用。兼容配置和导出目录保留原有 `MVA_` / `mva-` 命名。

## 登录态与凭据

- 抖音采集从 `secrets/douyin_cookie.txt` 读取 Cookie，再通过 `--cookies` 传入采集进程；保持 `LOGIN_TYPE="cookie"`。
- 本机扫码模块自动写入上述私有文件并设置 `600` 权限，浏览器登录态保存在 `MediaCrawler/browser_data/`。
- 不要提交、截图或打印 Cookie、模型密钥及浏览器登录目录。`secrets/`、浏览器数据、输出与虚拟环境由 `.gitignore` 排除。
- Cookie 是否有效以平台反馈为准。过期后在账号页重新连接；本机状态接口显示文件存在，不等同于平台已验证其有效性。
- `ENABLE_CDP_MODE=False` 是当前默认配置，不需要连接本机 Chrome 调试端口。

## 项目结构与数据流

```text
视频链接或分享文本
  → links.py 解析平台与链接
  → crawl.py 调用 MediaCrawler 获取元数据、视频与评论
  → parse_meta.py 统一平台字段
  → audio.py 调用 ffmpeg 提取音频
  → zgci.py 调用模型服务转写
  → analyze.py 进行结构化知识分析
  → render.py 生成 HTML、Markdown 与转写产物
  → pptx_export.py 生成演示稿
```

`app/cli.py` 编排流水线，`app/resume.py` 读取已保存的分析续渲染。`app/server.py` 提供 FastAPI 接口，`app/jobs.py` 管理任务队列，`app/db.py` 保存 SQLite 索引，`web/` 提供浏览器界面，`app/templates/report.html` 是离线报告模板。

## 当前限制与排查

- **采集受平台状态影响**：登录过期、页面变化与风控都可能导致失败。查看任务页失败阶段及本地 `crawler.log`，更新登录态后重试。
- **长音频按段转写**：时长不超过 35 秒时尝试整段；更长音频按 30 秒切分。请求失败会重试，任一分段请求最终失败则终止任务；转写质量仍需回查原视频。
- **分析结果需要核对**：作者观点与模型推导均来自转写分析，报告不提供独立事实核验。
- **素材同步有范围限制**：读取抖音页面候选卡片，受可见内容与页面结构影响；默认最多收集 200 条，再按时长和类别筛选，不保证完整账号历史。
- **PDF 依赖浏览器**：导出需要 Playwright Chromium 安装成功；失败时可先下载 HTML 或 Markdown。
- **部署范围为本机**：服务提供本地文件与账号操作接口，当前启动脚本仅监听本机地址。

开发问题与验收标准见 [SPEC.md](SPEC.md)，协作规则见 [AGENTS.md](AGENTS.md)。

## 对 MediaCrawler 的本地补丁

采集层基于 [NanmiCoder/MediaCrawler](https://github.com/NanmiCoder/MediaCrawler)。升级采集源码前，阅读其 [README](MediaCrawler/README.md) 并核对以下本地补丁：

1. `MediaCrawler/config/base_config.py`：保持 `ENABLE_CDP_MODE=False`、`LOGIN_TYPE="cookie"`、`BROWSER_LAUNCH_TIMEOUT=180`。原有 `COOKIES` 注入配置改由私有文件与运行时参数提供，勿将真实 Cookie 写入版本库。
2. `MediaCrawler/media_platform/{douyin,bilibili,xhs}/core.py`：首页导航使用 `goto(self.index_url, wait_until="domcontentloaded", timeout=60000)`。
3. `MediaCrawler/media_platform/douyin/login.py`：`begin()` 在 Cookie 模式跳过 `popup_login_dialog()`；`check_login_state()` 兼容存在 `sessionid/sid_tt` 的登录态。
4. `app/parse_meta.py`：兼容采集记录中的顶层 JSONL 字段，包括 `liked_count` 等互动数据。

## 上游来源与许可

项目包含 MediaCrawler 采集源码，其版权所有者为 **程序员阿江／Relakkes（relakkes@gmail.com），2024**。对应源码受 [非商业学习使用许可证 1.1](MediaCrawler/LICENSE) 约束，上游 README 与许可文件随源码保留。该许可限定非商业学习和研究用途；复制与分发时继续保留上游版权与许可声明。

视萃目前未另行声明覆盖整个项目的开源许可证，不应将本仓库解释为允许无条件商业使用。
