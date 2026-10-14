# 视萃（ShiCui） — 报告升级开发规格

目标：把 `report.html` 从"能用"升级到"能拿得出手"。视觉/交互 + 内容深度双线推进。
本文档按优先级排序，每项含验收标准。实施顺序建议：P0 → P1 → P2，每完成一项跑一次端到端验证。

## 现状（2026-10-05 端到端已验证）

- 流水线：链接解析 → MediaCrawler 采集 → ffmpeg 提音频 → ZGCI qwen-asr 转写 → glm 单轮分析 → render（单文件 report.html + pptx + md 系）
- 断点续渲：`python -m app.resume output/<run_dir>`（manifest.json 存元数据+分析结果，不重爬不重跑 LLM）
- 测试样本：`output/douyin_20261005_142607/`（12 分钟抖音视频，2.3万赞，转写 5604 字）

## 约束（红线）

1. Python 一律用 `MediaCrawler/.venv/bin/python`（py3.11），系统 python3 缺依赖
2. ZGCI：`hub.zgci.org`，key 在 `~/.hermes/.zgci_key`，SSL 坏的必须 `-k`/verify=False
3. report.html 必须保持**单文件**（用户离线双击打开）。外部 CDN 资源必须有离线降级
4. manifest.json 只加字段不删不改字段名（resume 兼容性）
5. MediaCrawler 是打了补丁的 fork，改动清单在 README.md「本地补丁」一节，不要动这些补丁
6. 用户可见文案全部中文
7. render 的输入只有 meta/analysis/transcript/comments 四个 dict —— 视觉改动在 render.py + pptx_export.py 内做，不许改上游模块的输出结构（除非 SPEC 明确要求）

---

## P0 — 修复（先做，半小时级）

### P0-1 评论只抓到 2 条
现状：目标视频有 439 条评论，报告只显示 2 条。
排查：`app/crawl.py` run_crawler 传参 `--max_comments_count_singlenotes 20` 已带；怀疑 (a) MediaCrawler 评论抓取对 cookie 模式登录态的翻页逻辑没触发，或 (b) `parse_meta.parse_comments` 的字段映射漏了大多数记录（只命中 2 条的结构）。
先看 `output/douyin_20261005_142607/crawl/detail_comments_*.jsonl` 实际行数：jsonl 行数 ≥ 20 → 映射问题修 parse_comments；行数 = 2 → 采集问题，查 MediaCrawler douyin 的评论抓取回调。
验收：新跑一条视频，报告评论区显示 ≥ 15 条，按点赞降序。

### P0-2 导图节点太少
现状：glm 生成的 mindmap_md 只有 5 个节点，导图几乎空白。
原因：`app/analyze.py` 的 prompt 对导图没有规模约束。
修法：prompt 里加硬约束——"mindmap_md 不少于 15 个节点，根下至少 3 个主分支，每个主分支至少 2 个子分支，叶子节点为 3-8 字短语"。
验收：重新分析（resume 会重跑 LLM？不会——analysis 存在 manifest。需要给 resume 加 `--reanalyze` 开关），导图 ≥ 15 节点。

## P1 — 视觉 + 交互

### P1-1 思维导图换 markmap
现状：手搓 CSS 嵌套 `<ul>`，无折叠无缩放。
做法：render.py `_mindmap_html` 改为输出 mindmap_md 原文 + `<script src="https://cdn.jsdelivr.net/npm/markmap-autoloader@0.18">`（render() 由 markmap 接管）；离线降级：window.onerror 或 1.5s 后检测 `.markmap` 未注入 → 显示现有 CSS 树（保留现实现为 fallback 函数）。
验收：联网打开可折叠/展开/缩放；断网打开仍显示完整树；打印时全部展开。

### P1-2 Slide 区块做成真演示稿
现状：300px 宽横滑小卡片。
做法：`.slide-card` 改 16:9（如 480×270）、编号角标、大标题、要点自动 1-2 行截断 + hover 展开；加 ←/→ 键盘翻页 + 全屏按钮（requestFullscreen + 横向滚动）。slides.pptx 同步：pptx_export 加三种版式（标题页/要点页/金句页），要点页限 5 条、金句页居中大字。
验收：键盘翻页流畅；pptx 打开无文字溢出；报告内 slide 数与 pptx 页数一致。

### P1-3 图表可视化
现状：互动数据只有文字徽章，结构时间轴只有竖排列表。
做法（纯 CSS/SVG，不引库）：
- 互动数据：likes/collects/shares/comments 横向条形图（div 宽度百分比，显示"2.3万"等标签）
- 内容结构：structure[] 若带时间戳 → 横向甘特条（占整条时间轴的比例块）；无时间戳 → 保持竖排但每段加序号圆点+时长徽章
验收：4 项数据条形图渲染且比例正确；结构图能直观看出各段占比；打印不糊。

### P1-4 设计感
做法：
- hero 背景改封面图 + backdrop 模糊 + 深色渐变遮罩（无封面时保持现状）
- 标题字体栈加 serif（`"Noto Serif SC", "Songti SC", serif`），正文保持 sans
- 深色模式 `@media (prefers-color-scheme: dark)`：背景/卡片/文字全 token 化（CSS 变量集中定义）
- 金句区：加引号装饰符 + 出处时间戳徽章
验收：亮/暗两种模式截图各一张；无低对比文字（WCAG AA）；hero 有封面图时明显更精致。

## P2 — 内容深度

### P2-1 分析多轮化
现状：glm 单轮直出，深度和证据密度不足。
做法：`app/analyze.py` 拆三轮：
1. **大纲轮**：输入转写全文 → 输出结构骨架 + 导图 + 观点候选（带转写定位：要求引用原文片段标记时间戳）
2. **扩写轮**：按大纲逐观点扩写（每观点带证据原文引用 ≤ 40 字）+ 金句（必须带 [mm:ss]）
3. **校验轮**：检查每条观点/金句在 transcript 中有原文支撑（字符串模糊匹配），无支撑的删或降级为"推测"
中间产物存 manifest（`analysis_drafts` 数组字段，只加不改）。resume 加 `--reanalyze` 跳过缓存重跑。
验收：抽查 5 条金句时间戳在转写中可定位原文；观点全部有证据引用；总 LLM 调用 ≤ 3 次。

### P2-2 金句时间戳
P2-1 的扩写轮顺带产出；render 的金句块加时间戳徽章 + 点击滚动到转写对应位置（id 锚点）。
验收：点击金句徽章 → 平滑滚动到转写该时间戳段落。

---

## 实施顺序与里程碑

1. M1（半天）：P0-1 + P0-2 + resume 的 `--reanalyze`
2. M2（1-2 天）：P1-4 → P1-3 → P1-2 → P1-1（先拿设计 token 和图表垫底，导图最后因为要处理 CDN 降级）
3. M3（1-2 天）：P2-1 + P2-2

每完成一个里程碑：跑 `./run.sh "<新链接>"` + `python -m app.resume`（验证兼容）+ 打开 report.html 人工过一遍验收项。
