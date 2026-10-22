# MediaCrawler 精简版改造记录（2026-10-22）

上游基线: 83c638b9d1b4daf72cc9824773a2b5687c120a52（见 upstream-baseline.txt）
完整备份: /tmp/MediaCrawler-backup-20261022（APFS 克隆，含改造前全部代码）

## 背景

视萃只调用 MediaCrawler 的一个子集：`--platform {xhs,dy,bili} --type detail --save_data_option jsonl --get_media yes --lt cookie`。
其余能力（关键词搜索、创作者模式、4 个无关平台、5 种数据库后端、词云、代理池供应商、滑块/扫码/短信登录、webui、API 服务）均为死重，全部移除。

## 删除清单

- 目录: `api/` `database/` `cache/` `proxy/providers/` `model/`(后恢复 3 个保留平台所需文件) `webui/` `docs/` `test/` `tests/` `.github/` `constant/`
- 平台: kuaishou / tieba / weibo / zhihu（media_platform + store + model + config 同步删）
- 存储: csv/json/db/sqlite/mongodb/excel/postgres 全部存储实现，仅保留 jsonl
- 词云: tools/words.py + async_file_writer 词云逻辑 + 配置项
- 滑块/扫码/手机验证码登录（视萃用主应用 auth 模块扫码，爬虫侧只保留 cookie 注入）
- 其他: recv_sms.py、redis 缓存、excel_store_base、配置里的死项

## 修改文件

- main.py: 工厂只注册 xhs/dy/bili；去掉 db init/excel flush/词云分支
- cmd_arg/arg.py: 平台/登录/存储枚举精简；删 init_db/tieba 归一化
- config/base_config.py: 平台配置合并进 base_config（原 7 个平台 config 删 4 留 3）；默认 HEADLESS=True、CRAWLER_TYPE=detail
- store/{douyin,xhs,bilibili}/_store_impl.py: 仅保留 Jsonl 实现；工厂表只留 jsonl
- media_platform/*/login.py: 仅保留 cookie 注入登录（B 站保留 SESSDATA 换发校验逻辑）
- proxy/: 只保留 static 代理供应商；IpCache(redis) 删除
- tools/: 恢复 crawler_util.py（cookie 转换工具被 login 依赖）；utils.py 恢复 `from .crawler_util import *`
- pyproject.toml / requirements.txt: 依赖从 35+ 收敛到 10（httpx/playwright/tenacity/typer/pydantic/aiofiles/pandas/pillow/pyexecjs/xhshow）

## 兼容性

- CLI 接口不变（主应用 app/sources/crawl.py 传参无需改动）
- jsonl 输出格式不变（app/sources/parse_meta.py 解析兼容）
- 本地补丁（docs/mediacrawler/local-patches.diff）全部保留生效：cookie 登录默认、CDP 关闭、goto 超时加固、sessionid 判定

## 验证

- 全模块 import 冒烟通过（40 个模块）
- `main.py --help` 正常
- 主应用 `./run.sh --help` 正常
- 真实样本断点续渲通过（report.html + slides.pptx 重新产出）
- 8099 端口服务端启动 + /api/v1/health + /api/v1/reports + 首页 200
- 代码体积（不含 .venv/browser_data）从 25M 减到 1.1M
