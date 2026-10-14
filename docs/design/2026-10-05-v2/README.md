# 拾知 · 长视频分析系统第二版原型

本版基于用户提供的参考图重新设计。交付为静态高保真效果图及交互规格；不是已经接入登录、视频处理或播放器的产品。

## 页面

| 页面 | 效果图 | 重点 |
|---|---|---|
| 完整长视频报告 | [长报告](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/images/04-report-full.png) | 视频信息、一句话总结、全程章节、重点时间轴、观点、思维导图与结构摘要 |
| 报告联动阅读 | [联动阅读](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/images/05-report-explore.png) | 同一片段关联章节、观点、关系图、原文及播放位置；重点片段串看 |
| 链接导入 | [导入](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/images/02-import.png) | 单个与批量入口、解析预览、完整报告内容选择 |
| 处理任务 | [任务](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/images/03-processing.png) | 长视频处理阶段、独立任务状态与恢复入口 |
| 账号连接 | [连接](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/images/01-connect.png) | 官方登录窗口概念、示例二维码、连接状态 |
| 知识库 | [知识库](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/images/06-library.png) | 保存整份报告、章节与观点检索、报告预览和个人批注 |

[打开全部效果图](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/index.html)。图片点击可查看原图。

## 设计取舍

保留参考图合理的纵向比例：紧凑视频信息、六章总览、左时间轴右观点、全宽导图。去除重复指标卡，改用一行元信息；以连续内容区、细分隔线、克制的深蓝灰白与中文无衬线排版统一全套页面。图中六章只是本次样例，不是产品对任何视频强制生成六章。

完整报告与联动阅读互补：完整报告展示全篇结构，联动阅读保留具体章节的解释与来源，不能把整个长视频压成三条短摘要。原文、观点、时间轴与导图共享来源定位；重点串看列出明确起止时间和队列总时长。

## 来源与实现边界

图中的《毛选》主题、章节、观点、引用和时间戳为原型示例，尚未解析真实视频。真实内容必须由用户提交的视频生成。本次未修改原分析流水线、登录配置或既有报告。

扫码、三小时完整处理、精准时间对齐与片段播放需在后续工程阶段验证。原型不把语音转写宣称为画面识别；离线完整报告阅读与需要联网的原视频播放需分别处理。

## 文件与生成记录

- [交互规格](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/ux-spec.md)
- [产品决策](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/product-decisions.md)
- [首轮专业生图提示词](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/prompts.md)
- [六页提示词 JSON](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/prompts.json)
- [视觉精修提示词](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/refinement-prompts.json)
- [参考图](/Users/rydersun/Desktop/MyProject/media-video-analyzer/docs/design/2026-10-05-v2/reference.png)

图片使用内置 imagegen 生成，先生成独立页面，再通过内置工具编辑收敛字号、配色和容器。完整报告单独执行连续版面精修及无衬线字体校正；其余页面执行统一视觉精修。首轮横向页面调用另附公共约束：参考图仅用于比例和视觉启发，输出为所指定的横向应用页面。原始草稿以 *-draft.png 保留，不进入预览导航。生成模型的像素与文字结果以最终 PNG 为准；前端实现时以交互规格落实字号、对比和键盘操作。

