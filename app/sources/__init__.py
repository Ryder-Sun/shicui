# -*- coding: utf-8 -*-
"""采集源适配层（可选模块）。

将平台采集链（链接解析 / MediaCrawler 调用 / 元数据归一 / 抖音登录 /
素材库同步）收拢在本包内，主程序（cli / jobs / server / resume）只通过
本包的公开接口调用，不直接 import crawl/links/parse_meta/auth/library。

商业构建不包含本包（及 MediaCrawler/ 目录），主程序在导入本包失败时
应给出「本版本不含平台采集功能」的中文提示并引导使用本地上传。

注意: 本包导出子模块本体（links/crawl/parse_meta/auth/library），
不重导出 parse_meta 函数——同名会遮蔽子模块属性。
"""
from . import auth, crawl, library, links, parse_meta
from .links import parse_input
from .titles_util import CATEGORY_NAMES, classify_title, group_key

__all__ = [
    "auth",
    "crawl",
    "library",
    "links",
    "parse_meta",
    "parse_input",
    "CATEGORY_NAMES",
    "classify_title",
    "group_key",
]
